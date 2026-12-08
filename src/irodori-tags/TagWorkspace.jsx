import React,{useEffect,useMemo,useState} from "react";
import {loadIrodoriTags,searchTags,SCOPED_TAGS,TIER_LABELS} from "./core.js";
import "./tag-workspace.css";

const ROW_HEIGHT=54, VIEW_HEIGHT=540, OVERSCAN=5;
const read=(key)=>{try{const value=JSON.parse(localStorage.getItem(key)||"[]");return Array.isArray(value)?value:[];}catch{return [];}};
const FAVORITES="irodori-tag-favorites", RECENT="irodori-tag-recent";
export function TagWorkspace({onInsertTag,notify}){
 const [rows,setRows]=useState([]),[error,setError]=useState("");
 const [query,setQuery]=useState(""),[tier,setTier]=useState(0),[view,setView]=useState("all"),[type,setType]=useState("descriptive"),[scroll,setScroll]=useState(0);
 const [favorites,setFavorites]=useState(()=>read(FAVORITES)),[recent,setRecent]=useState(()=>read(RECENT));
 useEffect(()=>{let live=true;loadIrodoriTags().then(r=>{if(live)setRows(r);}).catch(()=>{if(live)setError("公式辞書を読み込めませんでした");});return()=>{live=false;};},[]);
 useEffect(()=>{localStorage.setItem(FAVORITES,JSON.stringify(favorites));},[favorites]);
 useEffect(()=>{localStorage.setItem(RECENT,JSON.stringify(recent));},[recent]);
 const found=useMemo(()=>{const result=type==="scoped"?(tier?[]:SCOPED_TAGS.filter(([tag,meaning])=>`${tag} ${meaning}`.includes(query.trim().toLowerCase())).map(([tag,meaning])=>[tag,0,meaning])):searchTags(rows,query,{tier,limit:rows.length}).items;const id=([tag])=>type==="scoped"?`scope:${tag}`:tag;if(view==="favorites")return result.filter(row=>favorites.includes(id(row)));if(view==="recent"){const byTag=new Map(result.map(row=>[id(row),row]));return recent.flatMap(tag=>byTag.has(tag)?[byTag.get(tag)]:[]);}return result;},[rows,query,tier,view,type,favorites,recent]);
 const first=Math.max(0,Math.floor(scroll/ROW_HEIGHT)-OVERSCAN),visible=found.slice(first,first+Math.ceil(VIEW_HEIGHT/ROW_HEIGHT)+OVERSCAN*2);
 const mark=(tag)=>setRecent(old=>[tag,...old.filter(x=>x!==tag)].slice(0,50));
 const value=(tag)=>type==="scoped"?`<${tag}></${tag}>`:`[${tag}]`;
 const keyFor=(tag)=>type==="scoped"?`scope:${tag}`:tag;
 async function copy(tag){try{await navigator.clipboard.writeText(value(tag));mark(keyFor(tag));notify?.("コピーしました","success");}catch{notify?.("コピーできませんでした","error");}}
 const change=(setter,value)=>{setter(value);setScroll(0);};
 return <main className="irodori-tag-workspace">
  <header><h1>演技タグ辞書</h1><p>公式 Irodori v5 · {rows.length.toLocaleString()} 件</p></header>
  <section className="irodori-tag-catalog">
   <div className="irodori-tag-search"><input aria-label="タグ検索" placeholder="英語または日本語で検索" value={query} onChange={e=>change(setQuery,e.target.value)}/><select aria-label="種類" value={type} onChange={e=>{change(setType,e.target.value);setTier(0);}}><option value="descriptive">演技タグ</option><option value="scoped">範囲指定タグ</option></select><select aria-label="頻出度" disabled={type==="scoped"} value={tier} onChange={e=>change(setTier,Number(e.target.value))}><option value={0}>すべての頻出度</option>{[1,2,3].map(t=><option key={t} value={t}>{TIER_LABELS[t]}</option>)}</select><select aria-label="表示" value={view} onChange={e=>change(setView,e.target.value)}><option value="all">すべて</option><option value="favorites">お気に入り</option><option value="recent">最近使用</option></select></div>
   <p className="irodori-tag-help">日本語訳は機械翻訳です。挿入されるのは公式の英語表記です。</p>
   {error&&<p role="alert">{error}</p>}
   <details className="irodori-tag-scopes"><summary>範囲指定タグ（7種類）</summary><p>開始タグと終了タグで囲んだ範囲に適用します。</p>{SCOPED_TAGS.map(([tag,meaning])=><div key={tag}><code>{`<${tag}>…</${tag}>`}</code> · {meaning}</div>)}</details>
   <p className="irodori-tag-count">{found.length.toLocaleString()} 件</p>
   <div key={`${query}:${tier}:${view}:${type}`} className="irodori-tag-results" style={{height:VIEW_HEIGHT}} onScroll={e=>setScroll(e.currentTarget.scrollTop)}>
    <div style={{height:found.length*ROW_HEIGHT,position:"relative"}}>{visible.map(([tag,n,meaning],index)=>{const key=keyFor(tag);return <div key={key} className="irodori-tag-result" style={{position:"absolute",top:(first+index)*ROW_HEIGHT,height:ROW_HEIGHT,left:0,right:0}}><button type="button" aria-label={`${tag}を${favorites.includes(key)?"お気に入りから外す":"お気に入りに追加"}`} onClick={()=>setFavorites(old=>old.includes(key)?old.filter(x=>x!==key):[...old,key])}>{favorites.includes(key)?"★":"☆"}</button><span>{tag}{meaning&&` · ${meaning}`}</span><small data-tier={n}>{TIER_LABELS[n]}</small><button type="button" onClick={()=>copy(tag)}>コピー</button><button type="button" disabled={!onInsertTag} onClick={()=>{onInsertTag(value(tag));mark(key);}}>挿入</button></div>;})}</div>
   </div>
  </section>
 </main>;
}
