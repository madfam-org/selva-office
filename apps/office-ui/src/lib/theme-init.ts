/**
 * The part of the day/night theme the root layout needs on the server.
 *
 * Not a `'use client'` module on purpose. A server component that imports a
 * plain value from one gets a reference to a JavaScript chunk, not the value,
 * so React could only build <head> once that chunk had loaded. When it had not,
 * hydration failed (React error 418) and the whole page was rendered again.
 */
export const STORAGE_KEY = 'selva:theme-mode';
export const DAY_START_HOUR = 7;
export const NIGHT_START_HOUR = 19;

/**
 * Inline pre-hydration script body — stamped into the root layout <head>
 * so first paint already has the right palette. Mirrors readStoredMode +
 * resolveByClock in ThemeProvider; keep the three in sync
 * (ThemeProvider.test.tsx compares them at every hour).
 */
export const THEME_INIT_SCRIPT = `(function(){try{var m='auto';try{if(typeof localStorage!=='undefined'&&typeof localStorage.getItem==='function'){var r=localStorage.getItem('${STORAGE_KEY}');if(r==='day'||r==='night'||r==='auto')m=r;}}catch(e){}var h=new Date().getHours();var t=m==='auto'?(h>=${DAY_START_HOUR}&&h<${NIGHT_START_HOUR}?'day':'night'):m;document.documentElement.setAttribute('data-theme',t);}catch(e){document.documentElement.setAttribute('data-theme','night');}})();`;
