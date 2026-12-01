// Inference for the pinned Ownsei Haas Conformer and BLIP-2 Q-Former.
// Tensor dimensions in ggml are ordered innermost first.
#include <pybind11/numpy.h>
#include <pybind11/stl.h>
#include "ggml-cpp.h"
#include <cmath>
#include <map>
#include <stdexcept>

namespace py = pybind11;
using Tensor = ggml_tensor *;
using F32 = py::array_t<float, py::array::c_style>;

class Acoustics {
    ggml_backend_ptr backend;
    ggml_context_ptr weights, graph;
    ggml_backend_buffer_ptr buffer;
    ggml_gallocr_ptr allocator;
    std::map<std::string, Tensor> tensors;
    ggml_context *c = nullptr;

    Tensor w(const std::string &key) { return tensors.at(key); }
    Tensor affine(Tensor x, const std::string &key) {
        auto y = ggml_mul_mat(c, w(key + ".weight"), x);
        auto b = tensors.find(key + ".bias");
        return b == tensors.end() ? y : ggml_add(c, y, b->second);
    }
    Tensor norm(Tensor x, const std::string &key, float eps = 1e-5f) {
        return ggml_add(c, ggml_mul(c, ggml_norm(c, x, eps), w(key + ".weight")), w(key + ".bias"));
    }
    Tensor log_mel(Tensor samples, int frames) {
        int n = samples->ne[0];
        auto shifted = ggml_pad_ext(c, samples, 1, 0, 0, 0, 0, 0, 0, 0);
        auto pre = ggml_sub(c, samples, ggml_scale(c, ggml_view_1d(c, shifted, n, 0), 0.97f));
        auto kernel = ggml_reshape_3d(c, w("dft_real"), 512, 1, 257);
        auto centered_windows = ggml_im2col(c, kernel, pre, 160, 1, 256, 0, 1, 1, false, GGML_TYPE_F32);
        auto windows = ggml_view_2d(c, centered_windows, 512, frames, centered_windows->nb[1], 0);
        // Scale quiet inputs before the Vulkan backend packs matrix operands to FP16.
        // Undo the squared gain before filtering and adding the log guard.
        windows = ggml_scale(c, windows, 64.0f);
        auto real = ggml_mul_mat(c, w("dft_real"), windows);
        auto imag = ggml_mul_mat(c, w("dft_imag"), windows);
        ggml_prec_set_acc(real, GGML_PREC_F32);
        ggml_prec_set_acc(imag, GGML_PREC_F32);
        auto power = ggml_add(c, ggml_sqr(c, real), ggml_sqr(c, imag));
        auto filtered = ggml_mul_mat(c, w("mel_filters"), ggml_scale(c, power, 1.0f / 4096));
        ggml_prec_set_acc(filtered, GGML_PREC_F32);
        auto mel = ggml_log(c, ggml_add(c, filtered, w("log_guard")));
        auto bands = ggml_cont(c, ggml_transpose(c, mel));
        auto centered = ggml_sub(c, bands, ggml_mean(c, bands));
        auto var = ggml_scale(c, ggml_sum_rows(c, ggml_sqr(c, centered)), 1.0f / std::max(1, frames - 1));
        auto normalized = ggml_div(c, centered, ggml_add(c, ggml_sqrt(c, var), w("batch_norm_eps")));
        return ggml_cont(c, ggml_transpose(c, normalized));
    }
    Tensor subsample(Tensor x) {
        const std::string pre = "haas.encoder.pre_encode.";
        for (int layer : {0, 2, 3, 5, 6}) {
            auto key = pre + "conv." + std::to_string(layer);
            bool depthwise = layer == 2 || layer == 5;
            int step = depthwise || layer == 0 ? 2 : 1;
            int pad = step - 1;
            auto conv = depthwise ? ggml_conv_2d_dw_direct : ggml_conv_2d;
            x = conv(c, w(key + ".weight"), x, step, step, pad, pad, 1, 1);
            x = ggml_add(c, x, ggml_reshape_3d(c, w(key + ".bias"), 1, 1, 256));
            if (!depthwise)
                x = ggml_relu(c, x);
        }
        auto flat = ggml_cont_2d(c, ggml_permute(c, x, 0, 2, 1, 3), x->ne[0] * x->ne[2], x->ne[1]);
        return ggml_scale(c, affine(flat, pre + "out"), 32.0f);
    }
    Tensor heads(Tensor x, int heads) { return ggml_reshape_3d(c, x, x->ne[0] / heads, heads, x->ne[1]); }
    Tensor by_head(Tensor x) { return ggml_cont(c, ggml_permute(c, x, 0, 2, 1, 3)); }
    Tensor attend(Tensor logits, Tensor value) {
        int width = value->ne[0] * value->ne[1];
        auto v = ggml_cont(c, ggml_permute(c, value, 1, 2, 0, 3));
        auto p = ggml_soft_max(c, ggml_scale(c, logits, 1.0f / std::sqrt(value->ne[0])));
        auto out = ggml_mul_mat(c, v, p);
        return ggml_cont_2d(c, ggml_permute(c, out, 0, 2, 1, 3), width, p->ne[1]);
    }
    Tensor ffn(Tensor x, const std::string &pre, const std::string &i) {
        auto y = norm(x, pre + "norm_feed_forward" + i);
        auto key = pre + "feed_forward" + i + ".";
        y = affine(ggml_silu(c, affine(y, key + "linear1")), key + "linear2");
        return ggml_add(c, x, ggml_scale(c, y, 0.5f));
    }
    Tensor conformer(Tensor x, Tensor pos, const std::string &pre) {
        x = ffn(x, pre, "1");
        auto y = norm(x, pre + "norm_self_att");
        auto att = pre + "self_attn.";
        auto q = heads(affine(y, att + "linear_q"), 8);
        auto k = by_head(heads(affine(y, att + "linear_k"), 8));
        auto v = heads(affine(y, att + "linear_v"), 8);
        auto p = by_head(heads(affine(pos, att + "linear_pos"), 8));
        auto scores = ggml_mul_mat(c, k, by_head(ggml_add(c, q, w(att + "pos_bias_u"))));
        auto rel = ggml_mul_mat(c, p, by_head(ggml_add(c, q, w(att + "pos_bias_v"))));
        // For query i and key j select relative position T-1-i+j.
        int t = x->ne[1];
        rel = ggml_view_3d(c, rel, t, t, 8, rel->nb[1] - rel->nb[0], rel->nb[2], (t - 1) * rel->nb[0]);
        x = ggml_add(c, x, affine(attend(ggml_add(c, scores, ggml_cont(c, rel)), v), att + "linear_out"));
        auto conv = pre + "conv.";
        y = affine(norm(x, pre + "norm_conv"), conv + "pointwise_conv1");
        int width = x->ne[0];
        auto signal = ggml_view_2d(c, y, width, t, y->nb[1], 0);
        auto gate = ggml_view_2d(c, y, width, t, y->nb[1], width * y->nb[0]);
        y = ggml_mul(c, signal, ggml_sigmoid(c, gate));
        y = ggml_cont(c, ggml_transpose(c, y));
        y = ggml_pad_ext(c, y, 4, 4, 0, 0, 0, 0, 0, 0);
        y = ggml_ssm_conv(c, y, w(conv + "depthwise_conv.weight"));
        auto bn = conv + "batch_norm.";
        auto sd = ggml_sqrt(c, ggml_add(c, w(bn + "running_var"), w("batch_norm_eps")));
        y = ggml_div(c, ggml_sub(c, y, w(bn + "running_mean")), sd);
        y = ggml_add(c, ggml_mul(c, y, w(bn + "weight")), w(bn + "bias"));
        x = ggml_add(c, x, affine(ggml_silu(c, y), conv + "pointwise_conv2"));
        return norm(ffn(x, pre, "2"), pre + "norm_out");
    }
    Tensor bridge_attention(Tensor x, Tensor source, const std::string &pre) {
        auto key = pre + "attention.";
        auto q = by_head(heads(affine(x, key + "query"), 4));
        auto k = by_head(heads(affine(source, key + "key"), 4));
        auto v = heads(affine(source, key + "value"), 4);
        auto y = affine(attend(ggml_mul_mat(c, k, q), v), pre + "output.dense");
        return norm(ggml_add(c, y, x), pre + "output.LayerNorm", 1e-12f);
    }
    void begin() {
        graph.reset(ggml_init({16 * 1024 * 1024, nullptr, true}));
        c = graph.get();
        if (!c)
            throw std::bad_alloc();
    }
    F32 run(Tensor out, const std::vector<std::pair<Tensor, F32>> &inputs) {
        auto g = ggml_new_graph_custom(c, 8192, false);
        ggml_build_forward_expand(g, out);
        for (int i = 0; i < ggml_graph_n_nodes(g); ++i) {
            auto node = ggml_graph_node(g, i);
            if (!ggml_backend_supports_op(backend.get(), node))
                throw std::runtime_error(std::string("Unsupported Vulkan acoustic op: ") +
                                         ggml_op_desc(node));
        }
        if (!ggml_gallocr_alloc_graph(allocator.get(), g))
            throw std::bad_alloc();
        for (const auto &[t, a] : inputs)
            ggml_backend_tensor_set(t, a.data(), 0, a.nbytes());
        if (ggml_backend_graph_compute(backend.get(), g) != GGML_STATUS_SUCCESS)
            throw std::runtime_error("Vulkan acoustic graph failed");
        F32 result({out->ne[1], out->ne[0]});
        ggml_backend_tensor_get(out, result.mutable_data(), 0, result.nbytes());
        return result;
    }

  public:
    Acoustics(const std::string &libs, const std::string &device) {
        ggml_backend_load_all_from_path(libs.c_str());
        if (device.rfind("Vulkan", 0) != 0)
            throw std::runtime_error("Expected Vulkan device");
        backend.reset(ggml_backend_init_by_name(device.c_str(), nullptr));
        if (!backend)
            throw std::runtime_error("Cannot initialize " + device);
        weights.reset(ggml_init({4 * 1024 * 1024, nullptr, true}));
        allocator.reset(ggml_gallocr_new(ggml_backend_get_default_buffer_type(backend.get())));
    }
    void define(const std::string &key, std::vector<int64_t> shape, bool fp16) {
        if (shape.empty() || shape.size() > 4)
            throw std::runtime_error("Invalid weight " + key);
        std::reverse(shape.begin(), shape.end());
        tensors[key] =
            ggml_new_tensor(weights.get(), fp16 ? GGML_TYPE_F16 : GGML_TYPE_F32, shape.size(), shape.data());
    }
    void allocate() {
        buffer.reset(ggml_backend_alloc_ctx_tensors(weights.get(), backend.get()));
        if (!buffer)
            throw std::bad_alloc();
    }
    void upload(const std::string &key, py::array a) {
        auto t = w(key);
        if (!(a.flags() & py::array::c_style) || a.nbytes() != py::ssize_t(ggml_nbytes(t)))
            throw std::runtime_error("Invalid tensor " + key);
        ggml_backend_tensor_set(t, a.data(), 0, a.nbytes());
    }
    F32 encode(F32 samples, F32 position) {
        int t = std::max<int>(1, samples.size() / 160);
        if (samples.ndim() != 1 || samples.size() < 1 || position.ndim() != 2 || position.shape(1) != 1024 ||
            position.shape(0) != 2 * ((t + 7) / 8) - 1)
            throw std::runtime_error("Invalid PCM/position shape");
        begin();
        auto input = ggml_new_tensor_1d(c, GGML_TYPE_F32, samples.size());
        auto pos = ggml_new_tensor_2d(c, GGML_TYPE_F32, 1024, position.shape(0));
        auto x = subsample(log_mel(input, t));
        for (int i = 0; i < 24; ++i)
            x = conformer(x, pos, "haas.encoder.layers." + std::to_string(i) + ".");
        return run(x, {{input, samples}, {pos, position}});
    }
    F32 project(F32 frames) {
        if (frames.ndim() != 2 || frames.shape(0) < 1 || frames.shape(1) != 1024)
            throw std::runtime_error("Invalid encoder frames");
        begin();
        auto source = ggml_new_tensor_2d(c, GGML_TYPE_F32, 1024, frames.shape(0));
        auto x = norm(w("bridge.queries"), "bridge.encoder.layernorm", 1e-12f);
        for (int i = 0; i < 4; ++i) {
            auto pre = "bridge.encoder.encoder.layer." + std::to_string(i) + ".";
            x = bridge_attention(x, x, pre + "attention.");
            x = bridge_attention(x, source, pre + "crossattention.");
            auto y = ggml_gelu_erf(c, affine(x, pre + "intermediate_query.dense"));
            x = norm(ggml_add(c, x, affine(y, pre + "output_query.dense")), pre + "output_query.LayerNorm",
                     1e-12f);
        }
        return run(affine(norm(x, "bridge.output.0"), "bridge.output.1"), {{source, frames}});
    }
};

void bind_acoustics(py::module_ &m) {
    py::class_<Acoustics>(m, "Acoustics")
        .def(py::init<std::string, std::string>())
        .def("define", &Acoustics::define)
        .def("allocate", &Acoustics::allocate)
        .def("upload", &Acoustics::upload)
        .def("encode", &Acoustics::encode)
        .def("project", &Acoustics::project);
}
