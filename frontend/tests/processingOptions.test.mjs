import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import ts from "typescript";
const source = readFileSync(new URL('../src/processingOptions.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext}}).outputText;
const {missingProcessingModels} = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
const catalog = ['haas-ja-v1.0-f16','haas-ja-v1.0','index-nativelong-9b','firered-vad','silero-vad']
  .map(id => ({id, ready: false}));
const execution = {vad_engine: 'firered'}, filter = {enabled: false};
const missing = (mode, asr, executionOverride={}, filterOverride={}) => missingProcessingModels(
  catalog, mode, asr, 'index-nativelong-9b', {...execution,...executionOverride}, {...filter,...filterOverride},
).map(m => m.id);
test('single and batch processing require only models used by the selected stages', () => {
  assert.deepEqual(missing('translate','haas-ja-v1.0-f16'), ['index-nativelong-9b']);
  assert.deepEqual(missing('transcribe','haas-ja-v1.0',{vad_engine:'none'}), ['haas-ja-v1.0']);
  assert.deepEqual(missing('run','haas-ja-v1.0-f16'), ['haas-ja-v1.0-f16','index-nativelong-9b','firered-vad']);
});
test('Silero segmentation and FireRed filtering have independent requirements without duplicate entries', () => {
  assert.deepEqual(missing('transcribe','haas-ja-v1.0-f16',{vad_engine:'none'}), ['haas-ja-v1.0-f16']);
  assert.deepEqual(missing('transcribe','haas-ja-v1.0-f16',{vad_engine:'silero'},{enabled:true}),
    ['haas-ja-v1.0-f16','firered-vad','silero-vad']);
  assert.deepEqual(missing('transcribe','haas-ja-v1.0-f16',{}, {enabled:true}), ['haas-ja-v1.0-f16','firered-vad']);
  assert.deepEqual(missingProcessingModels(catalog.map(m => ({...m,ready:true})), 'run', 'haas-ja-v1.0-f16',
    'index-nativelong-9b', execution, filter), []);
});
test('a legacy Q5 pack only provides the embedded bridge', () => {
  const installed = [{id:'s2tt', ready:true, qformers:['hant-a']}];
  const missing = choice => missingProcessingModels(installed, 'translate', '', 's2tt', execution, filter, choice);
  assert.deepEqual(missing('hant-a'), []);
  assert.deepEqual(missing('hant-600'), installed);
  assert.deepEqual(missing('hans-300'), installed);
});

test('direct speech needs only the selected S2TT bridge and FireRed segmentation', () => {
  const models = [
    {id:'speech', ready:true, qformers:['hant-v2-350']},
    {id:'haas', ready:false}, {id:'silero-vad', ready:false}, {id:'firered-vad', ready:false},
  ];
  assert.deepEqual(missingProcessingModels(models,'speech_translate','haas','speech',
    {vad_engine:'silero'}, {enabled:true}, 'hant-v2-350').map(m=>m.id), ['firered-vad']);
});
