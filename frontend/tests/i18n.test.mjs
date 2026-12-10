import { preferencesFixture } from "./preferencesFixture.mjs";
import assert from "node:assert/strict";
import {readFileSync,readdirSync} from "node:fs";
import test from "node:test";
import ts from "typescript";
const dictionary=JSON.parse(readFileSync(new URL('../src/locales/zh-Hans.json',import.meta.url),'utf8'));
const english=JSON.parse(readFileSync(new URL('../src/locales/en.json',import.meta.url),'utf8'));
const fixture = await preferencesFixture("i18n");
const {t,locale,setLocale,localePreference,systemLocale}=fixture.client;
let browserLanguages = ['en-US'];
Object.defineProperty(globalThis, 'navigator', {configurable:true,value:{get languages(){return browserLanguages;},get language(){return browserLanguages[0] || 'en-US';}}});
globalThis.document={documentElement:{lang:''}};
globalThis.window={dispatchEvent:()=>true};

test('UI language is independent of translation settings and never converts unknown user text',()=>{
  assert.equal(locale(),'en');assert.equal(t('批量處理'),'Batch processing');
  setLocale('zh-Hans');assert.equal(t('批量處理'),'批量处理');assert.equal(document.documentElement.lang,'zh-CN');
  assert.equal(t('作品名：歡迎回來／こんにちは'),'作品名：歡迎回來／こんにちは');
  assert.equal('target_language' in fixture.disk(),false);
  setLocale('zh-Hant');
});

test('every application label has English and Simplified Chinese translations',()=>{
  const directory=new URL('../src/',import.meta.url);
  const missing=[];
  assert.deepEqual(Object.keys(dictionary).filter(k => !english[k]),[]);
  for(const name of readdirSync(directory).filter(n=>/\.tsx?$/.test(n))) {
    const file=ts.createSourceFile(name,readFileSync(new URL(name,directory),'utf8'),ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
    function walk(node) {
      // TSX constants also supply dynamic labels (for example VAD presets).
      if(name.endsWith('.tsx')&&ts.isStringLiteral(node)&&/[\u3400-\u9fff]/.test(node.text)&&!(node.text in dictionary))missing.push([name,node.text]);
      if(ts.isCallExpression(node)&&node.expression.getText(file)==='ui'){
        function checkLiteral(argument){
          if(ts.isStringLiteral(argument)&&/[\u3400-\u9fff]/.test(argument.text)&&!(argument.text in dictionary))missing.push([name,argument.text]);
          ts.forEachChild(argument,checkLiteral);
        }
        for(const argument of node.arguments)checkLiteral(argument);
      }
      ts.forEachChild(node,walk);
    }
    walk(file);
  }
  assert.deepEqual(missing,[]);
});


test('language picker labels use the active interface language', () => {
  for (const [language, labels] of [
    ['zh-Hant', ['跟隨系統', '繁體中文', '簡體中文', '英文']],
    ['zh-Hans', ['跟随系统', '繁体中文', '简体中文', '英文']],
    ['en', ['System default', 'Traditional Chinese', 'Simplified Chinese', 'English']],
  ]) {
    setLocale(language);
    assert.deepEqual([t('跟隨系統'), ...['zh-Hant', 'zh-Hans', 'en'].map(fixture.client.languageName)], labels);
  }
  setLocale('zh-Hant');
});

test('system language detection respects Chinese scripts, regions and preference order',()=>{
  for (const tag of ['zh-TW','zh-HK','zh-MO','zh-Hant','zh-Hant-CN','zh_CHt']) assert.equal(systemLocale([tag]),'zh-Hant',tag);
  for (const tag of ['zh-CN','zh-SG','zh-MY','zh-Hans','zh-Hans-TW','zh','ZH_cn']) assert.equal(systemLocale([tag]),'zh-Hans',tag);
  assert.equal(systemLocale(['en-US','ja-JP','zh-CN']),'en');
  assert.equal(systemLocale(['zh-TW','zh-CN']),'zh-Hant');
  assert.equal(systemLocale(['zh-CN','zh-TW']),'zh-Hans');
  assert.equal(systemLocale(['en-US','ja-JP']),'en');
  assert.equal(systemLocale([]),'en');
});

test('first visit follows system; saved manual choices survive and auto can be restored',async ()=>{
  await fixture.reset();browserLanguages=['zh-CN'];
  assert.equal(localePreference(),'auto');assert.equal(locale(),'zh-Hans');
  setLocale('zh-Hant');assert.equal(localePreference(),'zh-Hant');assert.equal(locale(),'zh-Hant');
  browserLanguages=['zh-TW'];setLocale('zh-Hans');assert.equal(locale(),'zh-Hans');
  setLocale('auto');assert.equal(localePreference(),'auto');assert.equal(locale(),'zh-Hant');
  browserLanguages=['zh-CN'];assert.equal(locale(),'zh-Hans');
  await fixture.reset({locale:'invalid'});assert.equal(localePreference(),'auto');
  assert.equal(t('匯出字幕'),'导出字幕');assert.equal(t('一般（預設）'),'一般（默认）');
  setLocale('zh-Hant');browserLanguages=['en-US'];
});

test('blocked browser storage still permits language switching for this session',async ()=>{
  await fixture.reset();
  const storage=globalThis.localStorage;
  globalThis.localStorage={getItem(){throw Error('blocked');},setItem(){throw Error('blocked');}};
  browserLanguages=['zh-CN'];
  try {
    await fixture.settings.loadInterfacePreferences();
    assert.equal(locale(),'zh-Hans');setLocale('zh-Hant');assert.equal(locale(),'zh-Hant');
    setLocale('auto');assert.equal(locale(),'zh-Hans');
  } finally {globalThis.localStorage=storage;browserLanguages=['en-US'];setLocale('zh-Hant');}
});

test('visible labels and accessibility attributes do not bypass localization',()=>{
  const directory=new URL('../src/',import.meta.url),missing=[];
  for(const name of readdirSync(directory).filter(n=>n.endsWith('.tsx'))){
    const file=ts.createSourceFile(name,readFileSync(new URL(name,directory),'utf8'),ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
    function walk(node){
      if(ts.isJsxText(node)){
        const text=node.getText(file).trim();
        if(/[\u3400-\u9fff]/.test(text))missing.push([name,text]);
      }
      if(ts.isJsxAttribute(node)&&node.initializer&&ts.isStringLiteral(node.initializer)&&/[\u3400-\u9fff]/.test(node.initializer.text))missing.push([name,node.getText(file)]);
      ts.forEachChild(node,walk);
    }
    walk(file);
  }
  assert.deepEqual(missing,[]);
});

test("English progress keeps exact track names and counters; the selected UI locale is persisted", async () => {
  await fixture.reset({locale:"en"});
  assert.equal(localePreference(), "en");
  assert.equal(fixture.client.uiMessage("已處理 64/103 句（每批最多 64 句）"), "Processed 64/103 cues (up to 64 per batch)");
  assert.equal(fixture.client.uiMessage("第3話: translate 完成"), "第3話: translate completed");
  assert.equal(fixture.client.uiMessage("第3話"), "第3話");
  assert.equal(fixture.client.uiMessage("第 1–64 句：輸入與預留輸出超過上下文容量；將此批拆小重新翻譯"),
    "Cues 1–64: The input and reserved output exceed the context window; Retrying in smaller batches");
  assert.equal(fixture.client.countLabel(1,"tracks"), "1 track");
  assert.equal(fixture.client.countLabel(2,"tracks"), "2 tracks");
  setLocale("zh-Hant");
});


test("download capacity messages preserve the path, available space and optional estimate", async () => {
  await fixture.reset({locale:"en"});
  const prefix = "磁碟空間不足：/mnt/作品 $1 所在磁碟只剩 250 MiB";
  const suffix = "。請清理空間後重試；已下載的檔案會保留供續傳。";
  const without = fixture.client.uiMessage(prefix + suffix);
  const withEstimate = fixture.client.uiMessage(prefix + "，此次準備預估至少需要 5.0 GiB 可用空間" + suffix);
  for (const text of [without, withEstimate]) {
    assert.match(text, /250 MiB/);
    assert.ok(text.includes("/mnt/作品 $1"));
    assert.ok(text.includes("resume the download"));
  }
  assert.ok(withEstimate.includes("5.0 GiB"));
  setLocale("zh-Hant");
});
