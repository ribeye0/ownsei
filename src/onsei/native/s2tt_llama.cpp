// Token and continuous-embedding decoding for the pinned b11541 backend.
#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include "llama-cpp.h"
#include "ggml-backend.h"
#include <algorithm>
#include <cstring>
#include <stdexcept>
#include <string>

namespace py = pybind11;
using Ids = py::array_t<int32_t, py::array::c_style>;
using Frames = py::array_t<float, py::array::c_style>;

class Decoder {
    llama_model_ptr model;
    llama_context_ptr ctx;
    llama_batch_ext_ptr batch;

    void position(int idx, int pos, bool output) {
        const llama_pos axes[] = {pos, pos, pos, 0};
        if (idx < 0 || !llama_batch_ext_set_pos(batch.get(), idx, axes) ||
            !llama_batch_ext_set_output_logits(batch.get(), idx, output))
            throw std::runtime_error("Invalid token or acoustic position in llama.cpp batch");
    }
    void process() {
        const auto rc = llama_process(ctx.get(), LLAMA_PROCESS_TYPE_DECODE, batch.get());
        if (rc != 0) throw std::runtime_error("llama_process failed: " + std::to_string(rc));
    }
public:
    Decoder(const std::string &file, const std::string &libs, int width, int vocab, const std::string &device) {
        ggml_backend_load_all_from_path(libs.c_str());
        llama_backend_init();
        if (!ggml_backend_dev_by_type(GGML_BACKEND_DEVICE_TYPE_GPU))
            throw std::runtime_error("llama.cpp GPU backend unavailable");
        auto mp = llama_model_default_params();
        ggml_backend_dev_t selected[] = {nullptr, nullptr};
        if (!device.empty()) {
            selected[0] = ggml_backend_dev_by_name(device.c_str());
            if (!selected[0]) throw std::runtime_error("Device unavailable: " + device);
            mp.devices = selected;
            mp.split_mode = LLAMA_SPLIT_MODE_NONE;
        }
        // Stream GPU weights through bounded staging buffers during load.
        mp.load_mode = LLAMA_LOAD_MODE_NONE;
        mp.n_gpu_layers = -1;
        model.reset(llama_model_load_from_file(file.c_str(), mp));
        if (!model || llama_model_n_embd_inp(model.get()) != width ||
            llama_vocab_n_tokens(llama_model_get_vocab(model.get())) != vocab)
            throw std::runtime_error("GGUF decoder and bridge/tokenizer dimensions do not match");
    }
    bool reserve(int tokens) {
        if (tokens < 1 || tokens > int(llama_model_n_ctx_train(model.get())))
            throw std::runtime_error("Subtitle prompt exceeds Nailong context");
        if (ctx && int(llama_n_ctx_seq(ctx.get())) >= tokens) return false;
        batch.reset();
        ctx.reset();
        auto cp = llama_context_default_params();
        cp.n_ctx = ((tokens + 1023) / 1024) * 1024;
        cp.n_seq_max = 2;
        cp.kv_unified = true;
        cp.n_batch = cp.n_ubatch = 256;
        cp.no_perf = true;
        ctx.reset(llama_init_from_model(model.get(), cp));
        if (!ctx) throw std::runtime_error("Cannot allocate llama.cpp context");
        batch.reset(llama_batch_ext_init(ctx.get()));
        if (!batch) throw std::runtime_error("Cannot allocate llama.cpp input batch");
        return true;
    }
    int capacity() const { return llama_n_ctx_seq(ctx.get()); }
    void clear(int seq) {
        if (!llama_memory_seq_rm(llama_get_memory(ctx.get()), seq, -1, -1))
            throw std::runtime_error("Cannot clear subtitle sequence");
    }
    void fork_prefix() {
        clear(1);
        llama_memory_seq_cp(llama_get_memory(ctx.get()), 0, 1, -1, -1);
    }
    void tokens(Ids ids, int seq, int pos, bool output) {
        auto input = ids.unchecked<1>();
        for (int offset = 0; offset < input.shape(0); offset += 256) {
            llama_batch_ext_clear(batch.get());
            int end = std::min<int>(offset + 256, input.shape(0));
            for (int i = offset; i < end; ++i)
                position(llama_batch_ext_add_token(batch.get(), seq, input(i)), pos+i,
                         output && i+1 == input.shape(0));
            process();
        }
    }
    void acoustic(Frames frames, int pos) {
        auto input = frames.unchecked<2>();
        if (input.shape(0) != 80 || input.shape(1) != llama_model_n_embd_inp(model.get()))
            throw std::runtime_error("Invalid Q-Former embedding shape");
        llama_batch_ext_clear(batch.get());
        for (int i = 0; i < input.shape(0); ++i) {
            llama_embd emb{input.data(i, 0), 1, size_t(input.shape(1))};
            position(llama_batch_ext_add_embd(batch.get(), 1, emb), pos+i, false);
        }
        process();
    }
    py::array_t<float> logits() {
        auto src = llama_get_logits_ith(ctx.get(), -1);
        if (!src) throw std::runtime_error("Missing next-token logits");
        py::array_t<float> out(llama_vocab_n_tokens(llama_model_get_vocab(model.get())));
        std::memcpy(out.mutable_data(), src, out.nbytes());
        return out;
    }
};
#ifdef OWNSEI_VULKAN
void bind_acoustics(py::module_ &);
PYBIND11_MODULE(_ownsei_vulkan, m) {
    bind_acoustics(m);
#else
PYBIND11_MODULE(_ownsei_llama, m) {
#endif
    py::class_<Decoder>(m, "Decoder")
        .def(py::init<const std::string &, const std::string &, int, int, const std::string &>(), py::arg("file"), py::arg("libs"), py::arg("width"), py::arg("vocab"), py::arg("device")="")
        .def("capacity", &Decoder::capacity).def("reserve", &Decoder::reserve).def("clear", &Decoder::clear)
        .def("fork_prefix", &Decoder::fork_prefix).def("tokens", &Decoder::tokens)
        .def("acoustic", &Decoder::acoustic).def("logits", &Decoder::logits);
}
