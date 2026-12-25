# -*- coding: utf-8 -*-
"""
A股候选名单 本地图形界面（浏览器版，散户参考版）
启动：python stock_app.py  （自动打开浏览器）
- 读取 stock_candidates.csv，网页表格展示，按板块/形态/关键词/估值/涨幅过滤
- 点选行查看明细，并绘制近60日前复权 K 线 + MA20
- “重新筛选”在后台调用 stock_screener.py 重新抓取行情并打分
说明：仅按公开行情与固定规则筛选，不构成任何买入/卖出建议。
"""
import csv
import os
import json
import re
import subprocess
import sys
import threading
import time
import webbrowser
import hashlib
import hmac
import uuid
import secrets
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote
from http.cookies import SimpleCookie
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(BASE, "stock_candidates.csv")
SCREENER = os.path.join(BASE, "stock_screener.py")
USERS_PATH = os.path.join(BASE, "users.json")
HISTORY_PATH = os.path.join(BASE, "history.jsonl")
WATCH_PATH = os.path.join(BASE, "watchlist.json")
ALERT_PATH = os.path.join(BASE, "alerts.jsonl")
SMS_PATH = os.path.join(BASE, "sms.json")
KLINE = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline"
PORT = 8765

# 每日固定取数节点（A股交易时段）
TIME_NODES = ["09:30", "10:30", "11:30", "13:00", "14:00", "15:00"]


def _node_min(label):
    h, m = label.split(":")
    return int(h) * 60 + int(m)


def nearest_slot(now):
    """把当前时刻归到最近的一个固定取数节点。"""
    cur = now.hour * 60 + now.minute
    return min(TIME_NODES, key=lambda n: abs(_node_min(n) - cur))

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

DETAIL_COLS = [
    "代码", "名称", "板块", "最新价", "涨跌幅%", "换手率%", "市盈率", "市净率",
    "MA5", "MA10", "MA20", "近20日涨幅%", "近60日涨幅%", "距60日高点%",
    "量比(vs20日均量)", "MACD", "均线形态", "综合评分", "形态判断",
    "参考观察点", "参考风控位", "参考止盈位",
]

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>A股强势候选名单（仅规则筛选 · 非投资建议）</title>
<style>
  :root{
    --bg:#eef2f7; --card:#ffffff; --line:#e7ecf2; --txt:#16202e; --muted:#667085;
    --red:#d43030; --green:#16a34a; --blue:#2563a8; --blue2:#3b82f6; --soft:#f4f7fc;
    --shadow:0 1px 3px rgba(16,24,40,.08),0 1px 2px rgba(16,24,40,.05);
  }
  *{box-sizing:border-box;}
  body{margin:0;font-family:"Microsoft YaHei",system-ui,-apple-system,sans-serif;background:linear-gradient(180deg,#edf1f7,#f6f8fb);color:var(--txt);min-height:100vh;}
  header{padding:18px 24px;background:var(--card);border-bottom:1px solid var(--line);box-shadow:var(--shadow);display:flex;flex-wrap:wrap;align-items:center;gap:12px;}
  header h1{font-size:19px;margin:0;letter-spacing:.5px;display:flex;align-items:center;gap:10px;}
  header h1::before{content:"";width:8px;height:20px;border-radius:4px;background:linear-gradient(180deg,var(--blue2),var(--blue));}
  .warn{color:var(--muted);font-size:12px;background:var(--soft);border:1px solid var(--line);padding:4px 10px;border-radius:999px;}
  .wrap{max-width:1280px;margin:0 auto;padding:18px 24px;}
  .bar{margin:0 0 16px;padding:14px 18px;display:flex;flex-wrap:wrap;gap:12px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:14px;box-shadow:var(--shadow);}
  label{font-size:13px;color:var(--muted);}
  select,input{padding:8px 10px;border:1px solid #d7dee8;border-radius:8px;font-size:13px;background:#fff;color:var(--txt);outline:none;transition:border-color .15s,box-shadow .15s;}
  select:focus,input:focus{border-color:var(--blue2);box-shadow:0 0 0 3px rgba(59,130,246,.15);}
  input[type=number]{width:84px;}
  button{padding:8px 16px;border:0;border-radius:8px;background:linear-gradient(135deg,var(--blue2),var(--blue));color:#fff;font-size:13px;cursor:pointer;box-shadow:0 1px 2px rgba(37,99,168,.25);transition:filter .15s,transform .05s;}
  button:hover{filter:brightness(1.08);}
  button:active{transform:translateY(1px);}
  button.ghost{background:#eef2f7;color:var(--txt);box-shadow:none;}
  button:disabled{opacity:.5;cursor:not-allowed;}
  .tablewrap{max-height:46vh;overflow:auto;border:1px solid var(--line);border-radius:14px;box-shadow:var(--shadow);background:var(--card);}
  table{border-collapse:collapse;width:100%;font-size:13px;background:var(--card);}
  thead th{position:sticky;top:0;background:#f4f7fb;color:#344054;font-weight:600;padding:11px 8px;border-bottom:1px solid var(--line);white-space:nowrap;text-align:center;z-index:1;}
  tbody td{padding:10px 8px;border-bottom:1px solid #eef1f5;text-align:center;white-space:nowrap;}
  tbody tr:hover{background:#f2f7ff;cursor:pointer;}
  tbody tr.active{background:#e8f1ff;}
  tbody td:nth-child(3){font-weight:600;}
  .up{color:var(--red);font-weight:600;} .down{color:var(--green);font-weight:600;}
  .detail{margin-top:16px;background:var(--card);border:1px solid var(--line);border-radius:14px;box-shadow:var(--shadow);padding:18px;}
  .detail h2{font-size:15px;margin:0 0 14px;display:flex;align-items:center;gap:8px;}
  .detail h2::before{content:"";width:6px;height:16px;border-radius:3px;background:var(--blue2);}
  .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px;font-size:13px;}
  .grid div{padding:8px 12px;background:var(--soft);border-radius:10px;}
  .grid b{color:var(--muted);font-weight:normal;display:inline-block;min-width:96px;}
  .full{grid-column:1/-1;}
  .note{margin-top:10px;font-size:12px;color:var(--muted);line-height:1.7;}
  .analysis{margin-top:14px;border-top:1px dashed var(--line);padding-top:12px;}
  .analysis .a-row{display:flex;gap:16px;flex-wrap:wrap;margin:8px 0;font-size:13px;align-items:center;}
  .analysis .a-row b{color:var(--muted);font-weight:normal;}
  .badge{padding:3px 12px;border-radius:999px;font-size:12px;background:#eef2f7;color:#344054;}
  .concl{margin-top:10px;font-size:13px;line-height:1.7;background:#f6f9ff;border-left:3px solid var(--blue2);border-radius:10px;padding:10px 12px;}
  .basis{margin-top:8px;background:var(--soft);border-radius:10px;padding:10px 12px;}
  .basis-title{font-size:12px;color:var(--muted);margin:2px 0 6px;}
  .basis ul{margin:4px 0;padding-left:18px;font-size:13px;line-height:1.8;}
  .zone{margin-top:8px;background:#fff;border:1px solid var(--line);border-left:3px solid var(--blue2);border-radius:10px;padding:10px 12px;}
  .zone-main{font-size:13px;font-weight:600;margin:2px 0;}
  .zone-sub{font-size:12px;color:var(--muted);margin:4px 0;}
  .zone-cell{font-size:12px;color:var(--blue);white-space:nowrap;}
  .status{margin-left:auto;font-size:12px;color:var(--muted);}
  canvas{background:#fff;border:1px solid var(--line);border-radius:10px;margin-top:12px;max-width:100%;}
</style>
</head>
<body>
<header>
  <h1>A股强势候选名单</h1>
  <span class="warn">仅按公开行情与固定规则筛选 · 不构成买入/卖出建议 · 盈亏自负</span>
  <span class="status" id="userBox" style="margin-left:auto;display:flex;gap:12px;align-items:center;"></span>
</header>
<div class="bar">
  <label>板块</label><select id="board"></select>
  <label>形态</label><select id="regime"></select>
  <label>关键词</label><input id="kw" placeholder="代码 / 名称" size="12">
  <label>市盈率≤</label><input id="peMax" type="number" step="5" placeholder="不限">
  <label>近20日涨幅%≤</label><input id="g20Max" type="number" step="5" placeholder="不限">
  <button class="ghost" onclick="resetFilter()">重置</button>
  <button id="refreshBtn" onclick="refresh()">重新筛选（抓取最新行情）</button>
  <label>个股查询</label><input id="queryCode" placeholder="代码 / 名称 如600000、浦发银行" size="16">
  <button id="queryBtn" onclick="queryStock()">分析该股</button>
  <span class="status" id="status"></span>
</div>
<div class="wrap">
  <div class="tablewrap">
    <table>
      <thead><tr id="head"></tr></thead>
      <tbody id="body"></tbody>
    </table>
  </div>
  <div class="detail">
    <h2>选中个股明细</h2>
    <div class="grid" id="detail"></div>
    <div id="analysis" class="analysis"></div>
    <div id="holdingsBox" class="analysis">
      <div class="a-row"><b>买入价/成本价</b><input id="entryPrice" type="number" step="0.01" placeholder="如 11.50" size="10"></div>
      <div id="holdings"></div>
    </div>
    <canvas id="chart" width="960" height="260"></canvas>
    <div class="note">价位（MA20 / 近20日高点 / 近10日低点 / 近60日高点）均由固定规则计算，是观察参考，不是下单指令；请结合基本面与大盘环境自行判断。K线为前复权日K，红线上涨、绿线下跌。</div>
  </div>
</div>

<script>
const COLS = ["排名","代码","名称","板块","最新价","涨跌幅%","换手率%","市盈率","近20日涨幅%","近60日涨幅%","距60日高点%","均线形态","MACD","综合评分","形态判断","参考买入观察位","参考买入细化位"];
const DETAIL = ["代码","名称","板块","最新价","涨跌幅%","换手率%","市盈率","市净率","MA5","MA10","MA20","近20日涨幅%","近60日涨幅%","距60日高点%","量比(vs20日均量)","MACD","均线形态","综合评分","形态判断","参考观察点","参考风控位","参考止盈位"];
let rows = [], selected = null;

function uniq(arr){return [...new Set(arr.filter(Boolean))].sort();}
function num(v){const n=parseFloat(v);return isNaN(n)?null:n;}

function fillSelect(id, values){
  const el = document.getElementById(id);
  const cur = el.value;
  el.innerHTML = '<option value="全部">全部</option>' + values.map(v=>`<option>${v}</option>`).join("");
  if([...el.options].some(o=>o.value===cur)) el.value = cur;
}

function filtered(){
  const b = document.getElementById("board").value;
  const r = document.getElementById("regime").value;
  const kw = document.getElementById("kw").value.trim().toLowerCase();
  const peMax = num(document.getElementById("peMax").value);
  const gMax = num(document.getElementById("g20Max").value);
  return rows.filter(x=>{
    if(b!=="全部" && x["板块"]!==b) return false;
    if(r!=="全部" && x["形态判断"]!==r) return false;
    if(kw){
      const nm=(x["名称"]||"").toLowerCase();
      const cd=(x["代码"]||"");
      if(!nm.includes(kw) && !cd.includes(kw)) return false;
    }
    if(peMax!==null){const pe=num(x["市盈率"]); if(pe===null||pe>peMax) return false;}
    if(gMax!==null){const g=num(x["近20日涨幅%"]); if(g===null||g>gMax) return false;}
    return true;
  });
}

function renderHead(){
  document.getElementById("head").innerHTML = COLS.map(c=>`<th>${c}</th>`).join("");
}

function render(){
  const data = filtered();
  const tbody = document.getElementById("body");
  tbody.innerHTML = data.map(x=>{
    const chg = num(x["涨跌幅%"]);
    const cls = chg===null?"":(chg>0?"up":chg<0?"down":"");
    const active = selected && selected["代码"]===x["代码"] ? "active":"";
    return `<tr class="${active}" onclick="pick('${x["代码"]}')">` + COLS.map(c=>{
      let v = x[c]||"";
      if(c==="涨跌幅%") v = `<span class="${cls}">${v}</span>`;
      else if(c==="参考买入观察位") v = `<span class="zone-cell">${esc(outerZoneText(x))}</span>`;
      else if(c==="参考买入细化位") v = `<span class="zone-cell">${esc(innerZoneText(x))}</span>`;
      return `<td>${v}</td>`;
    }).join("") + `</tr>`;
  }).join("");
  document.getElementById("status").textContent = `共 ${data.length} 只候选`;
  if(selected) showDetail(selected);
}

async function pick(code){
  selected = rows.find(x=>x["代码"]===code) || null;
  render();
  if(selected) loadKline(selected["代码"]);
}

function fnum(v){const n=parseFloat(v);return isNaN(n)?null:n;}
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':'&quot;'}[c]));}
function outerZoneText(x){
  const ma10=fnum(x["MA10"]), ma20=fnum(x["MA20"]);
  const regime=x["形态判断"]||"";
  if(regime==="走弱回避"||ma20===null) return "—";
  if(regime!=="偏多观察"||ma10===null) return ma20.toFixed(2)+"附近";
  let lo=ma20, hi=ma10; if(hi<lo){const t=lo;lo=hi;hi=t;}
  return lo.toFixed(2)+"~"+hi.toFixed(2);
}
function innerZoneText(x){
  const ma20=fnum(x["MA20"]);
  const regime=x["形态判断"]||"";
  if(regime==="走弱回避"||ma20===null) return "—";
  return (ma20*0.98).toFixed(2)+"~"+(ma20*1.02).toFixed(2);
}
function avg(a){return a.reduce((x,y)=>x+y,0)/a.length;}
function round2(v){return v===null||v===undefined||isNaN(v)?null:Math.round(v*100)/100;}
function maLast(arr,n){if(arr.length<n)return null;return avg(arr.slice(-n));}
function emaArr(vals,span){const a=2/(span+1);const e=[];let prev=null;for(const v of vals){prev=prev===null?v:a*v+(1-a)*prev;e.push(prev);}return e;}

async function fetchQuoteJS(sym){
  const r=await fetch('https://qt.gtimg.cn/q='+sym,{signal:AbortSignal.timeout(8000)});
  const buf=await r.arrayBuffer();
  const t=new TextDecoder('gbk').decode(buf);
  const m=t.match(/="([\s\S]*)"/);
  if(!m) throw new Error('行情返回异常');
  const f=m[1].split('~');
  if(!f[1]) throw new Error('未找到该股票（请核对6位代码）');
  return {name:f[1], chg:f[32], turn:f[38], pe:f[39], pb:f[46]};
}
async function fetchKlineJS(sym){
  const r=await fetch('https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param='+sym+',day,,,70',{signal:AbortSignal.timeout(8000)});
  const j=await r.json();
  const d=j.data[sym]; const kl=d.day||d.qfqday||[];
  if(kl.length<30) throw new Error('K线数据不足');
  const o=[],h=[],l=[],c=[],v=[];
  for(const row of kl){o.push(parseFloat(row[1]));h.push(parseFloat(row[2]));c.push(parseFloat(row[3]));l.push(parseFloat(row[4]));v.push(parseFloat(row[5]));}
  const ma20=[];for(let i=0;i<c.length;i++){ma20.push(i>=19?round2(avg(c.slice(i-19,i+1))):null);}
  return {o,h,l,c,v,ma20};
}
function buildRow(code,q,k){
  const c=k.c,h=k.h,l=k.l,v=k.v;
  const price=parseFloat(c[c.length-1]);
  const ma5=maLast(c,5),ma10=maLast(c,10),ma20=maLast(c,20);
  const e12=emaArr(c,12),e26=emaArr(c,26);
  const dif=c.map((_,i)=>e12[i]-e26[i]);
  const dea=emaArr(dif,9);
  const difNow=dif[dif.length-1],deaNow=dea[dea.length-1];
  const difPrev=dif[dif.length-2],deaPrev=dea[dea.length-2];
  const difUp=difNow>deaNow,gold=difNow>deaNow&&difPrev<=deaPrev;
  const ret20=c.length>=21?price/c[c.length-21]-1:null;
  const ret60=c.length>=61?price/c[c.length-61]-1:null;
  const high20=Math.max(...h.slice(-20)),high60=Math.max(...h.slice(-60)),low10=Math.min(...l.slice(-10));
  const volMa20=avg(v.slice(-20));
  const volRatio=volMa20>0?v[v.length-1]/volMa20:null;
  const drawdown=high60>0?price/high60-1:null;
  const bull=ma5!==null&&ma10!==null&&ma20!==null&&ma5>ma10&&ma10>ma20&&price>ma20;
  const above=ma20!==null&&price>ma20;
  let score=0;
  score+=bull?25:(above?12:0);
  score+=difUp?15:0; score+=gold?5:0;
  if(ret20!==null) score+=20*Math.max(Math.min((ret20*100+5)/20,1),0);
  if(volRatio!==null) score+=15*Math.max(Math.min((volRatio-0.5)/1.5,1),0);
  if(drawdown!==null) score+=15*Math.max(Math.min(1+drawdown/0.15,1),0);
  score=Math.round(Math.min(score,100)*10)/10;
  let regime;
  if(bull&&difUp) regime="偏多观察";
  else if(price<ma20&&!difUp) regime="走弱回避";
  else regime="震荡观望";
  let watch;
  if(regime==="偏多观察") watch=`回踩MA20(${ma20.toFixed(2)})不破可关注；放量突破近20日高点(${high20.toFixed(2)})为走强确认`;
  else if(regime==="震荡观望") watch=`站上MA20(${ma20.toFixed(2)})且DIF转正再关注；暂作震荡对待`;
  else watch="趋势偏弱，暂不关注";
  const risk=`参考风控：跌破MA20(${ma20.toFixed(2)})或近10日低点(${low10.toFixed(2)})需警惕`;
  const profit=`参考止盈：近60日高点(${high60.toFixed(2)})附近，或浮盈10%-15%分批兑现`;
  const board=code.startsWith("688")?"科创板":(code.startsWith("300")||code.startsWith("301")?"创业板":(code.startsWith("60")?"沪主板":"深主板"));
  const f=x=>{const n=parseFloat(x);return isNaN(n)?null:round2(n);};
  return {"代码":code,"名称":q.name,"板块":board,"最新价":round2(price),"涨跌幅%":f(q.chg),"换手率%":f(q.turn),"市盈率":f(q.pe),"市净率":f(q.pb),"MA5":round2(ma5),"MA10":round2(ma10),"MA20":round2(ma20),"近20日涨幅%":ret20===null?null:round2(ret20*100),"近60日涨幅%":ret60===null?null:round2(ret60*100),"距60日高点%":drawdown===null?null:round2(drawdown*100),"量比(vs20日均量)":round2(volRatio),"MACD":gold?"金叉":(difUp?"DIF>DEA":"DIF<DEA"),"均线形态":bull?"多头排列":(above?"站上MA20":"跌破MA20"),"综合评分":score,"形态判断":regime,"参考观察点":watch,"参考风控位":risk,"参考止盈位":profit};
}
function txSym(code){return (code.startsWith('60')||code.startsWith('688')?'sh':'sz')+code;}
function parseHint(text){
  const m=text.match(/v_hint="([\s\S]*)"/);
  if(!m) return [];
  const inner=m[1].replace(/\\u([0-9a-fA-F]{4})/g,(_,h)=>String.fromCharCode(parseInt(h,16)));
  const out=[];
  for(const seg of inner.split('^')){
    const p=seg.split('~');
    if(p.length<3||!/^\d{6}$/.test(p[1])) continue;
    const typ=p[4]||'';
    out.push({code:p[1],name:p[2],sym:p[0]+p[1],type:typ});
  }
  const stocks=out.filter(x=>x.type.startsWith('GP'));
  return stocks.length?stocks:out;
}
async function fetchSuggestJS(q){
  try{
    const r=await fetch('/api/suggest?q='+encodeURIComponent(q),{signal:AbortSignal.timeout(6000)});
    if(r.ok){const j=await r.json(); if(j.ok&&j.matches&&j.matches.length) return j.matches;}
  }catch(e){}
  const r=await fetch('https://smartbox.gtimg.cn/s3/?v=2&q='+encodeURIComponent(q)+'&t=all',{signal:AbortSignal.timeout(6000)});
  const buf=await r.arrayBuffer();
  return parseHint(new TextDecoder('gbk').decode(buf));
}
async function queryStock(){
  const input=document.getElementById('queryCode');
  const btn=document.getElementById('queryBtn');
  const q=input.value.trim();
  if(!q){document.getElementById('status').textContent='请输入6位代码或中文名称';return;}
  btn.disabled=true;
  document.getElementById('status').textContent='正在查询 '+q+' …';
  try{
    let code, sym;
    if(/^\d{6}$/.test(q)){
      code=q; sym=txSym(code);
    }else{
      const local=rows.find(x=>(x['名称']||'').toLowerCase().includes(q.toLowerCase())||(x['代码']||'').includes(q));
      let match;
      if(local){ match={code:local['代码'],name:local['名称'],sym:txSym(local['代码'])}; }
      else{
        const matches=await fetchSuggestJS(q);
        if(!matches.length) throw new Error('未找到匹配的A股，请核对名称或代码');
        match=matches[0];
      }
      code=match.code; sym=match.sym;
    }
    const qt=await fetchQuoteJS(sym);
    const k=await fetchKlineJS(sym);
    const row=buildRow(code,qt,k);
    selected=row;
    showDetail(row); showAnalysis(row); drawKline(k);
    document.getElementById('status').textContent='已分析：'+row['名称']+'（'+code+'）· 评分 '+row['综合评分'];
  }catch(e){
    let msg=e.message;
    if(/failed to fetch|networkerror|abort/i.test(msg)) msg='网络取数失败：若为静态快照，只能检索名单内个股；查询名单外名称请运行本地服务（双击启动器）';
    document.getElementById('status').textContent='查询失败：'+msg;
  }finally{btn.disabled=false;}
}

function analyze(x){
  const price=fnum(x["最新价"]), ma20=fnum(x["MA20"]);
  const g20=fnum(x["近20日涨幅%"]), dHi=fnum(x["距60日高点%"]);
  const vol=fnum(x["量比(vs20日均量)"]), pe=fnum(x["市盈率"]), turn=fnum(x["换手率%"]);
  let trend;
  if(x["均线形态"]==="多头排列" && price!==null && ma20!==null && price>=ma20) trend="多头趋势";
  else if(price!==null&&ma20!==null&&price>=ma20) trend="站上MA20";
  else trend="趋势偏弱";
  let volState;
  if(vol===null) volState="—";
  else if(vol>=2) volState="放量";
  else if(vol>=1) volState="温和放量";
  else if(vol>=0.7) volState="平量";
  else volState="缩量";
  let pos;
  if(dHi===null) pos="—";
  else if(dHi>=-3) pos="贴近阶段高点";
  else if(dHi>=-10) pos="高位震荡";
  else if(dHi>=-20) pos="已有回调";
  else pos="深度回调";
  let peState;
  if(pe===null||pe<=0) peState="亏损/不适用";
  else if(pe<15) peState="估值偏低";
  else if(pe<=40) peState="估值适中";
  else if(pe<=100) peState="估值偏高";
  else peState="估值很高";
  const risks=[];
  if(g20!==null&&g20>30) risks.push("短期涨幅偏大，注意追高与波动");
  if(turn!==null&&turn>15) risks.push("换手活跃偏高，波动可能较大");
  if(pe!==null&&pe>100) risks.push("估值偏高，需看业绩能否支撑");
  if(price!==null&&ma20!==null&&price<ma20) risks.push("价格在MA20下方，趋势偏弱，参考风控位");
  if(risks.length===0) risks.push("暂无明显极端信号，仍需结合大盘与基本面");
  const bits=[];
  bits.push(trend==="多头趋势"?"均线多头、短期趋势较强":trend==="站上MA20"?"价格站上MA20、趋势待确认":"价格偏弱、趋势待修复");
  bits.push("量能"+volState);
  if(g20!==null) bits.push("近20日"+(g20>=0?"上涨":"下跌")+Math.abs(g20).toFixed(1)+"%");
  const concl=bits.join("，")+"。"+risks.join("；")+"。";
  const ma=x["均线形态"]||"—";
  let maDesc;
  if(ma==="多头排列") maDesc="MA5>MA10>MA20，现价位于MA20上方，均线多头排列";
  else if(ma==="站上MA20") maDesc="现价站上MA20，但短期均线尚未形成多头排列";
  else maDesc="现价位于MA20下方，均线走弱";
  if(ma20!==null) maDesc+=`（MA20 ${ma20.toFixed(2)}）`;
  const macd=x["MACD"]||"—";
  const macdDesc=macd==="金叉"?"MACD当日金叉（DIF上穿DEA）":(macd==="DIF>DEA"?"MACD：DIF在DEA上方（偏多）":"MACD：DIF在DEA下方（偏空）");
  const basis=[maDesc,macdDesc];
  if(g20!==null) basis.push(`近20日涨幅 ${g20>=0?"+":""}${g20.toFixed(2)}%`);
  basis.push("量能："+volState+(vol!==null?`（量比 ${vol.toFixed(2)}）`:""));
  if(dHi!==null) basis.push(`距60日高点 ${dHi.toFixed(2)}%（${pos}）`);
  const regime=x["形态判断"]||"";
  const rule=regime==="偏多观察"?"判定规则：均线多头排列 且 DIF>DEA，命中「偏多观察」":regime==="走弱回避"?"判定规则：现价跌破MA20 且 DIF<DEA，命中「走弱回避」":"判定规则：既未同时满足多头排列+DIF>DEA，也未跌破MA20+DIF<DEA，归入「震荡观望」";
  const ma10=fnum(x["MA10"]);
  const riskNums=allPrices(x["参考风控位"]);
  const low10=riskNums.length>=2?riskNums[1]:null;
  let zone;
  if(regime==="走弱回避"||ma20===null){
    zone={kind:"none", text:ma20!==null?`趋势偏弱，暂不设观察区间，等待重新站上 MA20（${ma20.toFixed(2)}）`:"暂无可参考均线，暂不设观察区间"};
  }else{
    let oLow=ma20, oHigh=ma10!==null?ma10:ma20; if(oHigh<oLow){const t=oLow;oLow=oHigh;oHigh=t;}
    const iLow=round2(ma20*0.98), iHigh=round2(ma20*1.02);
    const toLow=price!==null?((iLow-price)/price*100):null;
    const toHigh=price!==null?((iHigh-price)/price*100):null;
    const outerText=regime==="偏多观察"
      ?`外层观察区间 ${oLow.toFixed(2)} ~ ${oHigh.toFixed(2)}（MA20 ~ MA10）`
      :`外层观察位 ${ma20.toFixed(2)}（MA20 附近）`;
    const innerText=regime==="偏多观察"
      ?`参考回踩位 ${ma20.toFixed(2)}，细化观察带 ${iLow.toFixed(2)} ~ ${iHigh.toFixed(2)}（MA20 ±2%）`
      :`参考观察位 ${ma20.toFixed(2)}，细化观察带 ${iLow.toFixed(2)} ~ ${iHigh.toFixed(2)}（MA20 ±2%），需放量站上再确认`;
    zone={kind:regime==="偏多观察"?"bull":"flat", outerText, innerText, low:iLow, high:iHigh, ref:ma20, toLow, toHigh};
  }
  return {trend, volState, pos, peState, risks, concl, basis, rule, zone, low10};
}

function showAnalysis(x){
  const box=document.getElementById("analysis");
  if(!x){box.innerHTML="";return;}
  const a=analyze(x);
  let zoneHtml='<div class="zone"><div class="basis-title">参考买入观察区间（规则测算 · 非买入指令）</div>';
  if(a.zone.kind==="none"){
    zoneHtml+='<div class="zone-main">'+esc(a.zone.text)+'</div>';
  }else{
    zoneHtml+='<div class="zone-main">'+esc(a.zone.innerText)+'</div>';
    zoneHtml+='<div class="zone-sub">'+esc(a.zone.outerText)+'</div>';
    const priceV=fnum(x["最新价"]);
    const side=(t,label)=>{if(t===null)return label+" —";return t>=0?label+" +"+t.toFixed(2)+"%（现价在其下方）":label+" 高于 "+Math.abs(t).toFixed(2)+"%";};
    zoneHtml+='<div class="zone-sub">现价 '+(priceV!==null?priceV.toFixed(2):"—")+'；到细化带上沿 '+side(a.zone.toHigh,"")+'，到细化带下沿 '+side(a.zone.toLow,"")+'</div>';
  }
  if(a.low10!==null) zoneHtml+='<div class="note">近10日低点 '+a.low10.toFixed(2)+' 为短期支撑失效参考；该区间由均线与近期低点规则计算，不是买入承诺，也不保证回踩后反弹，是否操作请自行判断、盈亏自负。</div>';
  zoneHtml+='</div>';
  box.innerHTML=
    '<div class="a-row"><b>趋势</b><span class="badge">'+a.trend+'</span>'+
    '<b>量能</b><span class="badge">'+a.volState+'</span>'+
    '<b>位置</b><span class="badge">'+a.pos+'</span>'+
    '<b>估值</b><span class="badge">'+a.peState+'</span></div>'+
    '<div class="a-row"><b>形态判断</b><span class="badge">'+(x["形态判断"]||"—")+'</span></div>'+
    '<div class="basis"><div class="basis-title">判断依据</div><ul>'+a.basis.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul><div class="note">'+esc(a.rule)+'</div></div>'+
    zoneHtml+
    '<div class="concl">技术面研判（规则测算，非投资建议）：'+a.concl+'</div>';
}

const ENTRY = {};
try{ Object.assign(ENTRY, JSON.parse(localStorage.getItem('entryPrices')||'{}')); }catch(e){}
function saveEntry(code, price){ if(code){ ENTRY[code]=price; try{localStorage.setItem('entryPrices',JSON.stringify(ENTRY));}catch(e){} } }
function extractPrice(text){ if(!text) return null; const pm=text.match(/\(([\d.]+)\)/); if(pm) return parseFloat(pm[1]); const m=text.match(/[\d.]+/g); return m?parseFloat(m[0]):null; }
function allPrices(text){ if(!text) return []; const re=/\(([\d.]+)\)/g; const out=[]; let m; while((m=re.exec(text))!==null) out.push(parseFloat(m[1])); return out; }

function renderHoldings(){
  const box=document.getElementById('holdings');
  const input=document.getElementById('entryPrice');
  if(!selected){ box.innerHTML=''; input.value=''; return; }
  const code=selected['代码'];
  const price=parseFloat(input.value);
  if(isNaN(price)||price<=0){ box.innerHTML=''; return; }
  saveEntry(code, price);
  const cur=fnum(selected['最新价']);
  const ma20=fnum(selected['MA20']);
  const riskP=extractPrice(selected['参考风控位'])||ma20;
  const profitP=extractPrice(selected['参考止盈位']);
  const pnl=cur!==null?(cur-price)/price*100:null;
  const perShare=cur!==null?cur-price:null;
  const status=pnl===null?'—':(pnl>0.01?'浮盈':(pnl<-0.01?'浮亏':'持平'));
  const rows=[];
  rows.push(`<b>成本价</b>${price.toFixed(2)}`);
  rows.push(`<b>现价</b>${cur!==null?cur.toFixed(2):'—'}`);
  if(pnl!==null) rows.push(`<b>浮动盈亏</b><span class="${pnl>=0?'up':'down'}">${perShare>=0?'+':''}${perShare.toFixed(2)} / ${pnl>=0?'+':''}${pnl.toFixed(2)}%（${status}）</span>`);
  if(ma20!==null&&cur!==null) rows.push(`<b>距MA20</b>${((cur-ma20)/ma20*100).toFixed(2)}%`);
  if(riskP!==null&&cur!==null) rows.push(`<b>到风控位空间</b>${((riskP-cur)/cur*100).toFixed(2)}%（${riskP.toFixed(2)}）`);
  if(profitP!==null&&cur!==null) rows.push(`<b>到止盈位空间</b>${((profitP-cur)/cur*100).toFixed(2)}%（${profitP.toFixed(2)}）`);
  box.innerHTML='<div class="a-row">'+rows.join('')+'</div><div class="note">按你填入的成本价测算浮动盈亏与参考价位距离，仅为持仓对照，不是加仓/卖出建议。</div>';
}

function showDetail(x){
  const box = document.getElementById("detail");
  const ep=document.getElementById('entryPrice');
  if(!x){box.innerHTML = "<div>在上方表格点选一只个股，这里显示参考观察点、风控位与止盈位。</div>";showAnalysis(null);ep.value='';renderHoldings();return;}
  box.innerHTML = DETAIL.map(c=>{
    const full = ["参考观察点","参考风控位","参考止盈位"].includes(c) ? "full":"";
    return `<div class="${full}"><b>${c}</b>${x[c]||""}</div>`;
  }).join("");
  ep.value=(x['代码']&&ENTRY[x['代码']])?ENTRY[x['代码']]:'';
  showAnalysis(x);
  renderHoldings();
}

function drawKline(k){
  const cv = document.getElementById("chart");
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  ctx.clearRect(0,0,W,H);
  if(!k || !k.c || !k.c.length){ctx.fillStyle="#6b7280";ctx.fillText("暂无K线数据",20,H/2);return;}
  const n = k.c.length;
  const padL=40, padR=12, padT=12, padB=20;
  let hi = Math.max(...k.h), lo = Math.min(...k.l);
  const pad = (hi-lo)*0.05 || 1; hi+=pad; lo-=pad;
  const x = i => padL + (W-padL-padR) * (i/(n-1));
  const y = v => padT + (H-padT-padB) * (1-(v-lo)/(hi-lo));
  // 网格与价格刻度
  ctx.strokeStyle="#eee"; ctx.fillStyle="#6b7280"; ctx.font="11px sans-serif";
  for(let g=0; g<=4; g++){
    const pv = lo + (hi-lo)*g/4; const py=y(pv);
    ctx.beginPath(); ctx.moveTo(padL,py); ctx.lineTo(W-padR,py); ctx.stroke();
    ctx.fillText(pv.toFixed(2),4,py+4);
  }
  const bw = Math.max(2,(W-padL-padR)/n*0.6);
  // 蜡烛
  for(let i=0;i<n;i++){
    const up = k.c[i]>=k.o[i];
    ctx.strokeStyle = up? "#c0392b":"#1e8449";
    ctx.fillStyle = up? "#c0392b":"#1e8449";
    ctx.beginPath(); ctx.moveTo(x(i),y(k.h[i])); ctx.lineTo(x(i),y(k.l[i])); ctx.stroke();
    const yo=y(k.o[i]), yc=y(k.c[i]);
    ctx.fillRect(x(i)-bw/2, Math.min(yo,yc), bw, Math.max(1,Math.abs(yc-yo)));
  }
  // MA20
  if(k.ma20){
    ctx.strokeStyle="#2563a8"; ctx.lineWidth=1.5; ctx.beginPath();
    k.ma20.forEach((v,i)=>{ if(v==null) return; const px=x(i),py=y(v); i===0?ctx.moveTo(px,py):ctx.lineTo(px,py);});
    ctx.stroke(); ctx.lineWidth=1;
  }
  ctx.fillStyle="#6b7280"; ctx.fillText("蓝线=MA20", W-110, 16);
}

async function loadKline(code){
  try{
    const res = await fetch("/api/kline?code="+code);
    const j = await res.json();
    drawKline(j.ok? j : null);
  }catch(e){ drawKline(null); }
}

function resetFilter(){
  ["board","regime"].forEach(id=>document.getElementById(id).value="全部");
  document.getElementById("kw").value="";
  document.getElementById("peMax").value="";
  document.getElementById("g20Max").value="";
  render();
}

async function load(){
  const res = await fetch("/api/data");
  rows = await res.json();
  fillSelect("board", uniq(rows.map(x=>x["板块"])));
  fillSelect("regime", uniq(rows.map(x=>x["形态判断"])));
  render();
}

async function refresh(){
  const btn = document.getElementById("refreshBtn");
  btn.disabled = true;
  document.getElementById("status").textContent = "正在抓取行情、计算指标，请稍候（约1-2分钟）…";
  try{
    const res = await fetch("/api/refresh", {method:"POST"});
    const j = await res.json();
    if(!j.ok) throw new Error(j.error||"筛选失败");
    rows = j.rows; selected = null;
    fillSelect("board", uniq(rows.map(x=>x["板块"])));
    fillSelect("regime", uniq(rows.map(x=>x["形态判断"])));
    render();
    document.getElementById("status").textContent = "筛选完成，已刷新名单。";
  }catch(e){
    document.getElementById("status").textContent = "刷新失败：" + e.message;
  }finally{ btn.disabled = false; }
}

["board","regime"].forEach(id=>document.getElementById(id).addEventListener("change",render));
["kw","peMax","g20Max"].forEach(id=>document.getElementById(id).addEventListener("input",render));
document.getElementById("entryPrice").addEventListener("input",renderHoldings);
renderHead();

async function initMe(){
  try{
    const r=await fetch('/api/me');
    if(r.status===401){location.href='/login';return;}
    const j=await r.json();
    if(j.ok){
      if(j.user.must_change){location.href='/change';return;}
      const box=document.getElementById('userBox');
      const admin=j.user.role==='admin'?' <a href="/admin" style="color:#2563a8;text-decoration:none;">管理后台</a>':'';
      box.innerHTML=`${esc(j.user.username)}（${j.user.role==='admin'?'管理员':'用户'}） <a href="/watch" style="color:#2563a8;text-decoration:none;">我的自选</a>${admin} <a href="#" onclick="logout();return false;" style="color:#2563a8;text-decoration:none;">退出</a>`;
    }
  }catch(e){ location.href='/login'; }
}
async function logout(){ await fetch('/api/logout',{method:'POST'}); location.href='/login'; }
initMe();
load();
</script>
</body>
</html>"""