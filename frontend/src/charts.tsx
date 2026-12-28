import {useLayoutEffect,useRef,useState,type ReactNode} from 'react';

// Dashboard figures, drawn as plain SVG/HTML. Colours were checked with the dataviz validator against the page
// (categorical: all checks pass; coral sits below 3:1, so every chart also has a table for screen readers and
// labels its latest values). Marks follow one spec: bars at most 24px thick, 4px rounded ends, square at the
// baseline, a 2px gap between neighbours, hairline solid gridlines, text in the text colours (never a series colour).
export const SERIES={touches:'#6f8fd0',newCounterparties:'#e37056',meetings:'#3a57a0'};
// Funnel steps are ordered, so they take one hue, light to dark.
const FUNNEL_RAMP=['#b9c8ea','#93a9df','#6f8fd0','#5070b8','#3a57a0'];

export function StatTiles({items}:{items:{label:string;value:number;emphasis?:boolean;href?:string}[]}) {
  return <ul className="stat-tiles">{items.map(item=>{
    const body=<><span className="stat-value">{item.value.toLocaleString()}</span><span className="stat-label">{item.label}</span></>;
    return <li key={item.label} className={'stat-tile'+(item.emphasis?' emphasis':'')}>{item.href?<a href={item.href}>{body}</a>:body}</li>;})}</ul>;
}

function useWidth<T extends HTMLElement>(){
  const ref=useRef<T>(null);const [width,setWidth]=useState(0);
  useLayoutEffect(()=>{const el=ref.current;if(!el)return;setWidth(el.clientWidth);const observer=new ResizeObserver(([entry])=>setWidth(Math.round(entry.contentRect.width)));observer.observe(el);return()=>observer.disconnect();},[]);
  return [ref,width] as const;
}
// Clean axis maximum: 1, 2, 5 × 10^n at or above the largest value.
function niceMax(value:number){if(value<=4)return 4;const power=10**Math.floor(Math.log10(value));return [1,2,2.5,5,10].map(n=>n*power).find(n=>n>=value)!;}
// A column with a 4px rounded top and a square foot on the baseline.
function column(x:number,y:number,w:number,h:number){const r=Math.min(4,h,w/2);return `M${x},${y+h}V${y+r}Q${x},${y} ${x+r},${y}H${x+w-r}Q${x+w},${y} ${x+w},${y+r}V${y+h}Z`;}

type Series={key:string;label:string;color:string};
export function GroupedColumns({title,series,rows,caption}:{title:string;series:Series[];rows:{label:string;detail:string;values:Record<string,number>}[];caption:string}) {
  const [ref,width]=useWidth<HTMLDivElement>();const [active,setActive]=useState<number|null>(null);
  const height=240,top=22,bottom=30,left=34;const plot=Math.max(0,width-left);const band=rows.length?plot/rows.length:0;
  const max=niceMax(Math.max(0,...rows.flatMap(r=>series.map(s=>r.values[s.key]))));const y=(v:number)=>top+(height-top-bottom)*(1-v/max);
  const bar=Math.max(4,Math.min(24,(band*0.72-2*(series.length-1))/series.length));const group=bar*series.length+2*(series.length-1);
  const ticks=[0,max/2,max];const every=width&&band<62?2:1;const last=rows.length-1;
  return <figure className="chart"><figcaption className="chart-title">{title}</figcaption>
    <ul className="chart-legend">{series.map(s=><li key={s.key}><svg width="12" height="12" aria-hidden="true"><rect width="12" height="12" rx="2" fill={s.color}/></svg>{s.label}</li>)}</ul>
    <div className="chart-plot" ref={ref} onMouseLeave={()=>setActive(null)}>{width>0&&<svg width={width} height={height} role="img" aria-label={caption}>
      {ticks.map(t=><g key={t}><line x1={left} x2={width} y1={y(t)} y2={y(t)} className="chart-grid"/><text x={left-8} y={y(t)} className="chart-tick" textAnchor="end" dominantBaseline="middle">{t.toLocaleString()}</text></g>)}
      {rows.map((row,i)=>{const x0=left+band*i+(band-group)/2;return <g key={row.label} className={active===i?'chart-group active':'chart-group'}>
        {series.map((s,j)=>{const v=row.values[s.key];const x=x0+j*(bar+2);return v>0&&<g key={s.key}><path d={column(x,y(v),bar,y(0)-y(v))} fill={s.color}/>{(i===last||active===i)&&<text x={x+bar/2} y={y(v)-6} className="chart-value" textAnchor="middle">{v}</text>}</g>;})}
        {i%every===0&&<text x={left+band*i+band/2} y={height-8} className="chart-tick" textAnchor="middle">{row.label}</text>}
        <rect x={left+band*i} y={top} width={band} height={height-top-bottom} fill="transparent" tabIndex={0} role="img" aria-label={row.detail+': '+series.map(s=>row.values[s.key]+' '+s.label).join(', ')} onMouseEnter={()=>setActive(i)} onFocus={()=>setActive(i)} onBlur={()=>setActive(null)}/>
      </g>;})}
      <line x1={left} x2={width} y1={y(0)} y2={y(0)} className="chart-axis"/>
    </svg>}
    {active!==null&&rows[active]&&<div className="chart-tooltip" role="status" style={{left:Math.min(Math.max(left+band*active+band/2,90),width-90)}}><strong>{rows[active].detail}</strong>{series.map(s=><span key={s.key}><i style={{background:s.color}} aria-hidden="true"/><b>{rows[active].values[s.key]}</b> {s.label}</span>)}</div>}</div>
    <ChartTable caption={caption} head={['Week',...series.map(s=>s.label)]} rows={rows.map(r=>[r.detail,...series.map(s=>r.values[s.key])])}/>
  </figure>;
}

export function FunnelBars({title,rows,caption}:{title:string;rows:{label:string;value:number}[];caption:string}) {
  const max=Math.max(1,...rows.map(r=>r.value));
  return <figure className="chart"><figcaption className="chart-title">{title}</figcaption>
    <ol className="funnel" aria-label={caption}>{rows.map((row,i)=><li key={row.label}><span className="funnel-label">{row.label}</span>
      <span className="funnel-track">{row.value>0&&<span className="funnel-bar" style={{width:`max(4px, calc((100% - 4ch) * ${row.value/max}))`,background:FUNNEL_RAMP[Math.min(i,FUNNEL_RAMP.length-1)]}}/>}<span className="funnel-value">{row.value.toLocaleString()}</span></span></li>)}</ol>
  </figure>;
}

function ChartTable({caption,head,rows}:{caption:string;head:string[];rows:ReactNode[][]}) {
  return <table className="sr-only"><caption>{caption}</caption><thead><tr>{head.map(h=><th key={h} scope="col">{h}</th>)}</tr></thead><tbody>{rows.map((r,i)=><tr key={i}>{r.map((c,j)=>j===0?<th key={j} scope="row">{c}</th>:<td key={j}>{c}</td>)}</tr>)}</tbody></table>;
}
