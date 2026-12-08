import React,{useEffect,useMemo,useState} from "react";
import {api} from "../api.js";
import {IrodoriTagTextarea} from "./IrodoriTagTextarea.jsx";
import {loadIrodoriTags,searchTags,SCOPED_TAGS,TIER_LABELS,SEARCH_HINTS} from "./core.js";
import "./tag-workspace.css";

const PAGE=100;
const SETTINGS_KEY="irodori-v5-tag-llm";
function getSettings(){try{return JSON.parse(localStorage.getItem(SETTINGS_KEY)||"{}");}catch{return {};}}
export function TagWorkspace({initialText="",initialDirection="",onApply,notify}){
 const [rows,setRows]=useState([]),[loadError,setLoadError]=useState("");
 const [query,setQuery]=useState(""),[tier,setTier]=useState(0),[page,setPage]=useState(0);
 const [text,setText]=useState(initialText),[direction,setDirection]=useState(initialDirection),[result,setResult]=useState("");
 const [settings,setSettings]=useState(getSettings),[models,setModels]=useState([]),[busy,setBusy]=useState(""),[error,setError]=useState(""),[unlisted,setUnlisted]=useState([]);
 useEffect(()=>{let live=true;loadIrodoriTags().then(r=>{if(live)setRows(r);}).catch(()=>{if(live)setLoadError("公式辞書を読み込めませんでした");});api.tagLlmConfig().then(c=>{if(live)setSettings(s=>({...s,baseUrl:s.baseUrl||c.base_url}));}).catch(()=>{});return()=>{live=false;};},[]);
 useEffect(()=>{localStorage.setItem(SETTINGS_KEY,JSON.stringify(settings));},[settings]);
 const found=useMemo(()=>searchTags(rows,query,{tier,limit:PAGE,offset:page*PAGE}),[rows,query,tier,page]);
 const pages=Math.max(1,Math.ceil(found.total/PAGE));
 const copy=async(value)=>{try{await navigator.clipboard.writeText(value);notify?.("コピーしました","success");}catch{notify?.("コピーできませんでした","error");}};
 async function discover(){setBusy("models");setError("");try{const r=await api.tagLlmModels(settings.baseUrl);setModels(r.models||[]);if(!settings.model&&r.models?.length===1)setSettings(s=>({...s,model:r.models[0]}));if(!r.models?.length)setError("利用できるモデルがありません");}catch(e){setError(e.message);}finally{setBusy("");}}
 async function generate(){setBusy("annotate");setError("");setResult("");setUnlisted([]);try{const r=await api.annotateTags({base_url:settings.baseUrl,model:settings.model,text,direction});setResult(r.text);setUnlisted(r.unlisted_tags||[]);}catch(e){setError(e.message);}finally{setBusy("");}}
 return <main className="irodori-tag-workspace">
  <header><div><small>IRODORI V5 / PERFORMANCE</small><h1>演技タグライブラリ</h1><p>公式学習辞書 · {rows.length.toLocaleString()} 件。英語タグを台詞に挿入します。</p></div></header>
  <div className="irodori-tag-workspace-grid">
   <section className="irodori-tag-catalog">
    <h2>公式タグ一覧</h2>
    <div className="irodori-tag-search"><input aria-label="タグ検索" placeholder="英語または日本語（例：ささやき、笑い）" value={query} onChange={e=>{setQuery(e.target.value);setPage(0);}}/><select aria-label="頻出度" value={tier} onChange={e=>{setTier(Number(e.target.value));setPage(0);}}><option value={0}>すべての頻出度</option>{[1,2,3].map(t=><option key={t} value={t}>{TIER_LABELS[t]}</option>)}</select></div>
    <p className="irodori-tag-help">日本語検索は代表的な感情・動作を英語の検索語に対応付けています（全件翻訳ではありません）。公式タグは自由記述も可能です。</p>
    {loadError&&<p role="alert">{loadError}</p>}
    <div className="irodori-tag-scopes"><strong>範囲指定タグ</strong>{SCOPED_TAGS.map(([tag,meaning])=><button type="button" key={tag} onClick={()=>copy("<"+tag+"></"+tag+">")} title={meaning}>{tag} · {meaning}</button>)}</div>
    <div className="irodori-tag-page"><span>{found.total.toLocaleString()} 件 · {page+1}/{pages} ページ</span><button type="button" disabled={page===0} onClick={()=>setPage(p=>p-1)}>前へ</button><button type="button" disabled={page+1>=pages} onClick={()=>setPage(p=>p+1)}>次へ</button></div>
    <div className="irodori-tag-results">{found.items.map(([tag,n])=><div key={tag} className="irodori-tag-result"><span>{tag}</span><small data-tier={n}>{TIER_LABELS[n]}</small><button type="button" onClick={()=>copy("["+tag+"]")}>コピー</button></div>)}</div>
   </section>
   <section className="irodori-tag-director">
    <h2>AI演技ディレクター</h2><p>LLMに台詞を渡して、話す内容を変えずに演技タグを提案させます。生成前に接続先を確認してください。</p>
    <label>OpenAI互換API URL<input value={settings.baseUrl||""} onChange={e=>{setSettings(s=>({...s,baseUrl:e.target.value}));setModels([]);}} placeholder="http://127.0.0.1:8080/v1"/></label>
    <div className="irodori-tag-search"><label>LLMモデル<input list="irodori-tag-models" value={settings.model||""} onChange={e=>setSettings(s=>({...s,model:e.target.value}))} placeholder="モデルID"/><datalist id="irodori-tag-models">{models.map(m=><option key={m} value={m}/>)}</datalist></label><button type="button" disabled={Boolean(busy)||!settings.baseUrl} onClick={discover}>{busy==="models"?"取得中…":"モデル一覧を取得"}</button></div>
    <label>台詞</label><IrodoriTagTextarea enabled value={text} rows={5} onValueChange={setText} aria-label="タグ提案の元台詞" maxLength={4000}/>
    <label>演技指示（任意）<textarea value={direction} onChange={e=>setDirection(e.target.value)} rows={3} maxLength={1000} placeholder="例：最初は穏やかに、途中で少し驚いて、最後は優しく"/></label>
    <button type="button" className="primary-button" disabled={Boolean(busy)||!text.trim()||!settings.baseUrl||!settings.model?.trim()} onClick={generate}>{busy==="annotate"?"LLMで提案中…":"LLMでタグを提案"}</button>
    {error&&<p role="alert">{error}</p>}
    {result&&<><label>タグ付き台詞（編集可能）</label><IrodoriTagTextarea enabled value={result} rows={7} onValueChange={setResult} aria-label="タグ提案結果"/>{unlisted.length>0&&<p className="irodori-tag-help">公式頻出辞書に未収録の自由記述: {unlisted.join("、")}</p>}<div className="irodori-tag-search"><button type="button" onClick={()=>copy(result)}>結果をコピー</button>{onApply&&<button type="button" className="primary-button" onClick={()=>onApply(result)}>元の行に適用</button>}</div></>}
    <p className="irodori-tag-help">ローカルのOpenAI互換APIを使用します。明示設定したHTTPSプロバイダーも利用可能です。APIキーはサーバー環境変数で管理され、画面には保存しません。</p>
   </section>
  </div>
 </main>;
}
