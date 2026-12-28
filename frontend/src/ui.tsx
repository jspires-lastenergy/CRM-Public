import { useCallback, useEffect, useId, useRef, useState, type ReactNode, type KeyboardEvent } from 'react';
import { api } from './api';

export const message = (error: unknown) => error instanceof Error ? error.message : 'Unable to complete the request.';
export const date = (value: string) => {
  const parsed = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(Number(value.slice(0,4)), Number(value.slice(5,7))-1, Number(value.slice(8,10))) : new Date(value);
  return parsed.toLocaleDateString(undefined, {month:'short',day:'numeric',year:'numeric'});
};
export const time = (value: string) => new Date(value).toLocaleString(undefined,{month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'});
export const localNow = () => {const d=new Date(); return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);};
export function Feedback({children,success=false}:{children:ReactNode;success?:boolean}) {
  return children ? <div className={success?'feedback success':'feedback error'} role={success?'status':'alert'}>{children}</div> : null;
}
function keepDialogFocus(event:KeyboardEvent<HTMLDialogElement>) {
  if(event.key!=='Tab')return;
  const dialog=event.currentTarget;
  const controls=Array.from(dialog.querySelectorAll<HTMLElement>('a[href],button,input,select,textarea,summary,[tabindex]')).filter(element=>element.tabIndex>=0&&!element.matches(':disabled')&&element.getClientRects().length>0);
  const first=controls[0],last=controls.at(-1);const active=document.activeElement;
  if(!first){event.preventDefault();dialog.focus();return;}
  if(event.shiftKey&&(active===first||!controls.includes(active as HTMLElement))){event.preventDefault();last?.focus();}
  else if(!event.shiftKey&&active===last){event.preventDefault();first.focus();}
}
export function Modal({title,close,children}:{title:string;close:()=>void;children:ReactNode}) {
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{const el=ref.current!;const before=document.activeElement as HTMLElement|null;el.showModal();el.querySelector<HTMLElement>('input:not([readonly]):not([disabled]),textarea:not([readonly]):not([disabled]),select:not([disabled])')?.focus();return()=>{el.close();before?.focus();};},[]);
  return <dialog ref={ref} onKeyDown={keepDialogFocus} onCancel={e=>{e.preventDefault();close();}} aria-labelledby="dialog-title"><div className="dialog-heading"><h2 id="dialog-title">{title}</h2><button className="icon-button" onClick={close} aria-label="Close Dialog">×</button></div>{children}</dialog>;
}
export function RecordPanel({title,eyebrow='Record Details',close,children,actions}:{title:string;eyebrow?:string;close:()=>void;children:ReactNode;actions?:ReactNode}) {
  const ref=useRef<HTMLDialogElement>(null);const heading=useRef<HTMLHeadingElement>(null);const outside=useRef(false);const titleId=useId();
  useEffect(()=>{const element=ref.current!;const before=document.activeElement as HTMLElement|null;const overflow=document.body.style.overflow;const padding=document.body.style.paddingRight;const scrollbar=window.innerWidth-document.documentElement.clientWidth;const currentPadding=parseFloat(getComputedStyle(document.body).paddingRight)||0;element.showModal();if(scrollbar>0)document.body.style.paddingRight=(currentPadding+scrollbar)+'px';document.body.style.overflow='hidden';heading.current?.focus({preventScroll:true});return()=>{element.close();document.body.style.overflow=overflow;document.body.style.paddingRight=padding;if(before?.isConnected)before.focus({preventScroll:true});};},[]);
  const isOutside=(x:number,y:number)=>{const box=ref.current!.getBoundingClientRect();return x<box.left||x>box.right||y<box.top||y>box.bottom;};
  return <dialog ref={ref} onKeyDown={keepDialogFocus} className="record-panel" aria-labelledby={titleId} onCancel={event=>{event.preventDefault();close();}} onPointerDown={event=>{outside.current=isOutside(event.clientX,event.clientY);}} onPointerUp={event=>{if(outside.current&&isOutside(event.clientX,event.clientY))close();outside.current=false;}}>
    <header className="record-panel-header"><div><span className="record-panel-eyebrow">{eyebrow}</span><h2 ref={heading} tabIndex={-1} id={titleId}>{title}</h2></div><button className="record-panel-close" aria-label={'Close '+eyebrow} onClick={close}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button></header>
    {actions&&<div className="record-panel-actions">{actions}</div>}<div className="record-panel-body">{children}</div>
  </dialog>;
}
export function Pagination({page,next,previous,change}:{page:number;next:boolean;previous:boolean;change:(p:number)=>void}) {
  return next||previous ? <div className="pagination"><button disabled={!previous} onClick={()=>change(page-1)}>Previous</button><span>Page {page}</span><button disabled={!next} onClick={()=>change(page+1)}>Next</button></div> : null;
}
// keep: a filter change (same view, different URL) leaves the current data on screen, dimmed, until the new data arrives.
export function useResource<T>(url:string|null,{keep=false}:{keep?:boolean}={}) {
  const [data,setData]=useState<T|null>(null);const [error,setError]=useState('');const [loading,setLoading]=useState(false);const [revision,setRevision]=useState(0);const lastUrl=useRef(url);
  // Clear data only when the URL changes (unless keep); a reload keeps the current view on screen until fresh data arrives.
  useEffect(()=>{let current=true;if(lastUrl.current!==url){if(!keep||!url)setData(null);lastUrl.current=url;}setError('');if(!url){setLoading(false);return;}setLoading(true);
    api<T>(url).then(value=>{if(current)setData(value);}).catch(e=>{if(current)setError(message(e));}).finally(()=>{if(current)setLoading(false);});
    return()=>{current=false;};
  },[url,revision]);
  const reload=useCallback(()=>setRevision(v=>v+1),[]);
  return {data,error,loading,reload};
}
// A long list that loads further pages as it is scrolled. Changing the URL starts again from the top;
// reload refreshes what is already on screen, keeping it visible until the fresh rows arrive.
export function useScrollingList<T>(url:string|null,pageSize=100) {
  type Loaded={url:string|null;pages:T[][];count:number|null};
  const [loaded,setLoaded]=useState<Loaded>({url,pages:[],count:null});const [wanted,setWanted]=useState({url,pages:1,revision:0});
  const [error,setError]=useState('');const [loading,setLoading]=useState(false);
  // A new URL starts again at one page; the previous list never shows under new filters.
  const target=wanted.url===url?wanted:{url,pages:1,revision:wanted.revision};
  const current=loaded;
  useEffect(()=>{if(!url){setLoading(false);return;}let live=true;
    const have=loaded.url===url&&target.revision===lastRevision.current?loaded.pages.length:0;
    const numbers=Array.from({length:target.pages-have},(_,i)=>have+i+1);if(!numbers.length)return;
    lastRevision.current=target.revision;setLoading(true);setError('');
    const join=url.includes('?')?'&':'?';
    Promise.all(numbers.map(n=>api<{count:number;results:T[]}>(url+join+'page='+n+'&page_size='+pageSize))).then(results=>{if(!live)return;
      setLoaded(old=>({url,count:results[results.length-1].count,pages:[...(old.url===url&&have?old.pages.slice(0,have):[]),...results.map(r=>r.results)]}));
    }).catch(e=>{if(live)setError(message(e));}).finally(()=>{if(live)setLoading(false);});
    return()=>{live=false;};
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[url,target.pages,target.revision]);
  const lastRevision=useRef(target.revision);
  const items=current.pages.flat();const more=current.count!==null&&items.length<current.count;
  const loadMore=useCallback(()=>{if(!loading&&more)setWanted(w=>({url,pages:(w.url===url?w.pages:1)+1,revision:w.revision}));},[loading,more,url]);
  // Reload fetches every page already shown again, so the list keeps its place.
  const reload=useCallback(()=>setWanted(w=>({url,pages:Math.max(1,w.url===url?w.pages:1),revision:w.revision+1})),[url]);
  return {items,count:current.count,error,loading,more,loadMore,reload};
}
// Placed after a scrolling list: loads the next rows as it comes near view, with a button as a fallback.
export function LoadMore({list,label}:{list:{items:unknown[];count:number|null;loading:boolean;more:boolean;loadMore:()=>void};label:string}) {
  const marker=useRef<HTMLDivElement>(null);
  useEffect(()=>{const node=marker.current;if(!node||!list.more)return;const watcher=new IntersectionObserver(entries=>{if(entries.some(e=>e.isIntersecting))list.loadMore();},{rootMargin:'600px'});watcher.observe(node);return()=>watcher.disconnect();},[list.more,list.loadMore]);
  if(list.count===null)return null;
  return <div className="load-more" ref={marker} role="status">{list.count?<span className="muted">Showing {list.items.length.toLocaleString()} of {list.count.toLocaleString()} {label}</span>:null}{list.more&&<button disabled={list.loading} onClick={list.loadMore}>{list.loading?'Loading…':'Load More'}</button>}</div>;
}
// On narrow screens, keep search visible and fold the other filters behind one button.
export function FilterPanel({className,children}:{className:string;children:ReactNode}) {
  const [open,setOpen]=useState(false);
  return <div className={'filter-panel'+(open?' open':'')}><button type="button" className="filter-toggle" aria-expanded={open} onClick={()=>setOpen(v=>!v)}>{open?'Hide Filters':'Filters'}</button><div className={className}>{children}</div></div>;
}
export function ResourceState({resource}:{resource:{loading:boolean;error:string;reload:()=>void}}) {
  // Loading shows as a thin bar at the top of the window, so the page below never shifts; screen readers still hear it.
  return <>{resource.loading&&<div className="loading-bar" role="status"><span className="sr-only">Loading…</span></div>}<Feedback>{resource.error}</Feedback>{resource.error&&<button className="retry" onClick={resource.reload}>Retry</button>}</>;
}
