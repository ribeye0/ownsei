import { readPreference, writePreference } from "./interfacePreferences";
import {useEffect,useState} from "react";
import {locale,localeTag,localePreference,setLocale,type LocalePreference} from "./i18n";
export function usePreferences() {
  const [language,updateLanguage]=useState(locale), [languagePreference,updatePreference]=useState(localePreference);
  const [theme,updateTheme]=useState(()=>readPreference("ownsei:theme")==="mocha"?"mocha":"classic");
  useEffect(()=>{
    document.documentElement.lang=localeTag(language);
    document.title = "Ownsei · " + (language === "en" ? "Japanese audio subtitles" : language === "zh-Hans" ? "音声字幕工具" : "音聲字幕工具");
    document.documentElement.dataset.theme=theme;
    const favicon=document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if(favicon)favicon.href=theme==="mocha"?"/ownsei-logo-dark.webp":"/ownsei-logo.webp";
  },[language,theme]);
  useEffect(()=>{
    const update=()=>{updateLanguage(locale());updatePreference(localePreference());};
    window.addEventListener("ownsei:preferences",update);
    window.addEventListener("languagechange",update);
    return()=>{
      window.removeEventListener("ownsei:preferences",update);
      window.removeEventListener("languagechange",update);
    };
  },[]);
  return {language,languagePreference,theme,setLanguage:(value:LocalePreference)=>{
    setLocale(value);updateLanguage(locale());updatePreference(localePreference());
  },setTheme:(value:string)=>{writePreference("ownsei:theme",value);updateTheme(value);}};
}
