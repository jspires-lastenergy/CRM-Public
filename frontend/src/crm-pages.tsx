import { useState, type FormEvent } from 'react';
import { api, type Organization, type Activity, type Page } from './api';
import type {Shared,Filters,SavedView,NextAction,Options} from './types';
import {Contacts} from './contacts';
import {Select} from './controls';
export {Contacts} from './contacts';
import {LegacyFields} from './dashboard';
import {Feedback,FilterPanel,LoadMore,Modal,Pagination,ResourceState,date,time,message,useResource,useScrollingList} from './ui';
import {OrganizationForm} from './forms';
import {CorrespondenceForm,CorrespondenceList} from './correspondence';
import {DeleteButton} from './deletion';
import {NextSteps} from './next-steps';
import {MILESTONE_FLAGS} from './copy';

// Columns follow the Commercial Workbook's Deal Tracker sheet, in its order. Sortable columns map to a server-side sort key.
// First Touch through Overdue are calculated on the server with the workbook's formulas (crm/tracker.py workbook_values).
const COLUMNS:[string,string][]=[['tracker_id','ID'],['name','Counterparty'],['','Project / Site'],['record_type','Record Type'],['segment','Segment'],['market','Market'],['tier','Tier'],['lead','Lead'],['','Support'],['stage','Stage'],['','Status'],['','Instrument'],
  ['first_touch','First Touch'],['last_interaction','Last Interaction'],['','Days Since'],['','Stale'],['outreach_level','Outreach Level'],...MILESTONE_FLAGS.map(([name]):[string,string]=>['',name]),['','Next Step'],['reply_due','Reply Due'],['','Overdue'],['','Email Format (confidence)'],['','Company Context'],['','Notes & Key Blocker']];
// Deal Tracker columns the page already shows from CRM fields; imported copies of them are not repeated as source details.
const WORKBOOK_COLUMNS=new Set(['ID','Counterparty','Record Type','Segment','Market','Tier','Status','Project / Site','Instrument','Lead','Support','Stage','Outreach Level','Sent','Reply','Meeting','NDA','Site Screen','First Touch','Last Interaction','Days Since','Stale','Next Step','Reply Due','Overdue','Action Key','Notes & Key Blocker','Company Context','Email Format (confidence)']);
const Flag=({on}:{on:boolean})=><td className="flag-cell">{on?<span aria-label="Yes">✓</span>:<span className="sr-only">No</span>}</td>;
const Text=({value}:{value?:string})=><td className="text-cell">{value?<span className="clamp" title={value}>{value}</span>:'—'}</td>;

export function OrganizationList({shared,query=''}:{shared:Shared;query?:string}) {
  const initial=new URLSearchParams(query);
  const [scope,setScope]=useState(initial.get('scope')||'team');
  const empty:Filters={q:'',lead:'',stage:'',follow_up:'',record_type:''};
  const [filters,setFilters]=useState<Filters>({q:initial.get('q')||'',lead:initial.get('lead')||'',stage:initial.get('stage')||'',follow_up:initial.get('follow_up')||'',record_type:initial.get('record_type')||''});
  const [stale,setStale]=useState(initial.get('stale')==='true');const [sort,setSort]=useState(initial.get('sort')||'tracker_id');
  const [modal,setModal]=useState<'new'|'save'|null>(null);const [selectedView,setSelectedView]=useState('');const [notice,setNotice]=useState('');const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  const params=new URLSearchParams({...filters,scope,stale:String(stale),sort});
  const records=useScrollingList<Organization>('/api/organizations/?'+params);
  const views=useResource<SavedView[]>('/api/saved-views/');const options=useResource<Options>('/api/options/');
  function change(key:keyof Filters,value:string){setFilters(f=>({...f,[key]:value}));setSelectedView('');}
  function sortBy(key:string){setSort(sort===key?'-'+key:key);}
  async function saveView(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');try{const view=await api<SavedView>('/api/saved-views/','POST',{name:data.get('name'),filters:{...filters,stale:stale?'true':'',sort}});views.reload();setSelectedView(String(view.id));setModal(null);setNotice('View saved.');}catch(e){setError(message(e));}finally{setBusy(false);}}
  async function removeView(){setBusy(true);setError('');try{await api('/api/saved-views/'+selectedView+'/','DELETE');views.reload();setSelectedView('');setNotice('Saved view removed.');}catch(e){setError(message(e));}finally{setBusy(false);}}
  function applyView(value:string){setSelectedView(value);const view=views.data?.find(v=>String(v.id)===value);const saved=view?.filters||{};
    setFilters({...empty,q:saved.q||'',lead:saved.lead||saved.owner||'',stage:saved.stage||'',follow_up:saved.follow_up||'',record_type:saved.record_type||''});setStale(saved.stale==='true');setSort(saved.sort||'tracker_id');}
  return <><div className="page-heading"><h1>Deal Tracker</h1><div className="heading-actions">{shared.canWrite&&<button className="primary" onClick={()=>setModal('new')}>+ New Organization</button>}</div></div>
    <Feedback success>{notice}</Feedback><Feedback>{error}</Feedback><Feedback>{views.error}</Feedback>
    <FilterPanel className="filter-bar"><label className="search-label">Search<input type="search" value={filters.q} onChange={e=>change('q',e.target.value)} placeholder="Name, market, site or contact"/></label>
      <Select label="Scope" value={scope} onChange={v=>{setScope(v);}}><option value="team">Team</option><option value="mine">Personal</option></Select>
      <Select label="Lead" value={filters.lead} onChange={v=>change('lead',v)}><option value="">All Leads</option><option value="none">Unassigned</option>{shared.owners.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}{!!options.data?.lead_names.length&&<optgroup label="From the Commercial Workbook">{options.data.lead_names.map(n=><option key={n} value={"name:"+n}>{n}</option>)}</optgroup>}</Select>
      <Select label="Stage" value={filters.stage} onChange={v=>change('stage',v)}><option value="">All Stages</option>{shared.stages.map(s=><option key={s.key} value={s.key}>{s.name}</option>)}</Select>
      <Select label="Record Type" value={filters.record_type} onChange={v=>change('record_type',v)}><option value="">All Types</option><option value="none">Not Set</option>{options.data?.record_types.map(t=><option key={t}>{t}</option>)}</Select>
      <Select label="Follow-Up" value={filters.follow_up} onChange={v=>change('follow_up',v)}><option value="">All Organizations</option><option value="overdue">Overdue</option><option value="due_soon">Due within 7 Days</option><option value="none">No Open Next Steps</option></Select>
      <label className="check-label"><input type="checkbox" checked={stale} onChange={e=>{setStale(e.target.checked);}}/>Needs Follow-Up</label>
      <Select label="Saved View" value={selectedView} onChange={v=>applyView(v)}><option value="">Current Filters</option>{views.data?.map(v=><option key={v.id} value={v.id}>{v.name}</option>)}</Select>
      <div className="filter-actions"><button onClick={()=>{setError('');setModal('save');}}>Save View</button>{selectedView&&<button disabled={busy} onClick={()=>void removeView()}>Remove View</button>}</div>
    </FilterPanel>
    <div className="table-meta"><span className="muted record-count">{records.count?.toLocaleString()??'—'} {records.count===1?'Organization':'Organizations'}</span></div>
    <ResourceState resource={records}/><div className="table-wrap scrolling-table" tabIndex={0} aria-busy={records.loading}><table className="crm-data-table organization-table deal-tracker-table"><thead><tr>{COLUMNS.map(([key,label])=>{const active=sort.replace('-','')===key;return <th key={label} aria-sort={key&&active?(sort.startsWith('-')?'descending':'ascending'):undefined}>{key?<button type="button" className="sort-button" onClick={()=>sortBy(key)}>{label}<span aria-hidden="true">{active?(sort.startsWith('-')?' ↓':' ↑'):''}</span></button>:label}</th>;})}</tr></thead>
      <tbody>{records.items.map(org=>{const calc=org.workbook;const source=org.legacy_fields||{};
        return <tr key={org.id}>
        <td className="date-cell">{org.tracker_id}</td>
        <td><a className="record-link" href={'#organization/'+org.id}>{org.name}<span aria-hidden="true">↗</span></a></td>
        <Text value={org.project_site}/><td>{org.record_type||'—'}</td><td>{org.segment||'—'}</td><td>{org.market||'—'}</td><td>{org.tier||'—'}</td>
        <td>{org.lead?org.lead_name:<span className="muted">{org.lead_name||'—'}</span>}</td><td>{org.support_names.join(', ')||<span className="muted">{org.legacy_support||'—'}</span>}</td>
        <td><span className="badge">{org.stage_name}</span></td><td>{source['Status']||'—'}</td><td>{org.instrument||'—'}</td>
        <td className="date-cell">{org.first_touch?date(org.first_touch):'—'}</td><td className="date-cell">{org.last_interaction?date(org.last_interaction):'—'}</td>
        <td className="number-cell">{calc.days_since??'—'}</td><Flag on={!!calc.stale}/>
        <td className="number-cell">{calc.outreach_level}</td>{MILESTONE_FLAGS.map(([name])=><Flag key={name} on={!!calc.milestones[name]}/>)}
        <Text value={org.next_step}/><td className="date-cell">{org.follow_up_date?date(org.follow_up_date):'—'}</td><Flag on={!!calc.overdue}/>
        <td>{source['Email Format (confidence)']||'—'}</td><Text value={source['Company Context']}/><Text value={org.notes}/>
      </tr>;})}</tbody></table>{records.count===0&&<div className="empty">No organizations match</div>}<LoadMore list={records} label="Organizations"/></div>
    {modal==='new'&&<OrganizationForm shared={shared} close={()=>setModal(null)} saved={org=>{window.location.hash='organization/'+org.id;}}/>}
    {modal==='save'&&<Modal title="Save View" close={()=>setModal(null)}><form className="stack" onSubmit={saveView}><Feedback>{error}</Feedback><label>Name<input name="name" required maxLength={60}/></label><button className="primary" disabled={busy}>{busy?'Saving…':'Save View'}</button></form></Modal>}
  </>;
}

// One organization: its reach-out history leads; Deal Tracker details, next steps and contacts sit beside it.
export function OrganizationDetail({id,shared,query=''}:{id:string;shared:Shared;query?:string}) {
  const org=useResource<Organization>('/api/organizations/'+id+'/');const [page,setPage]=useState(1);const [editing,setEditing]=useState(false);const [logging,setLogging]=useState(false);const [notice,setNotice]=useState('');
  const sourceActivity=new URLSearchParams(query).get('activity');
  const activities=useResource<Page<Activity>>('/api/organizations/'+id+'/activities/?'+new URLSearchParams({page:String(page),...(sourceActivity?{activity:sourceActivity}:{})}));
  const sources=useResource<{source:string;external_id:string;row_number:number;imported_at:string}[]>('/api/organizations/'+id+'/sources/');
  const steps=useResource<Page<NextAction>>('/api/actions/?status=open&organization='+id);
  const o=org.data;
  // Deal Tracker columns in workbook order, then the calculated outreach columns.
  const source=o?.legacy_fields||{};const calc=o?.workbook;
  const facts:[string,string][]=o?[['Project / Site',o.project_site],['Record Type',o.record_type],['Segment',o.segment],['Market',o.market],['Tier',o.tier],['Lead',o.lead?o.lead_name:o.legacy_lead],['Support',o.support_names.join(', ')||o.legacy_support],['Status',source['Status']],['Instrument',o.instrument],['Next Step',o.next_step],['Reply Due',o.follow_up_date?date(o.follow_up_date):''],['Email Format (confidence)',source['Email Format (confidence)']],['Company Context',source['Company Context']],['Notes & Key Blocker',o.notes],['Website',o.website],['Locations',o.locations.join('; ')]]:[];
  const outreach:[string,string][]=o&&calc?[['First Touch',o.first_touch?date(o.first_touch):'—'],['Last Interaction',o.last_interaction?date(o.last_interaction):'—'],['Days Since',calc.days_since==null?'—':String(calc.days_since)],['Stale',calc.stale?'Yes':'No'],
    ['Outreach Level',String(calc.outreach_level)],['Milestones Reached',MILESTONE_FLAGS.filter(([name])=>calc.milestones[name]).map(([name])=>name).join(', ')||'None yet'],['Overdue',calc.overdue?'Yes':'No']]:[];
  const refresh=()=>{activities.reload();steps.reload();org.reload();};
  return <><a className="back-link" href="#deal-tracker">← Deal Tracker</a><ResourceState resource={org}/>{o&&<>
    <div className="page-heading"><div><h1>{o.name}</h1><p className="heading-meta"><span className="muted">{o.tracker_id}</span><span className="badge">{o.stage_name}</span>{o.is_stale&&<span className="overdue-text">Follow-Up Needed</span>}{o.last_interaction&&<span className="muted">Last activity {date(o.last_interaction)}</span>}</p></div>
      {shared.canWrite&&<div className="heading-actions"><DeleteButton kind="organization" id={o.id} createdBy={o.created_by} shared={shared} onDeleted={()=>{window.location.hash='deal-tracker';}}/><button onClick={()=>setEditing(true)}>Edit Organization</button><button className="primary" onClick={()=>setLogging(true)}>+ Log Activity</button></div>}</div>
    <Feedback success>{notice}</Feedback>
    <div className="record-layout">
      <div className="record-main">
        <section aria-labelledby="correspondence-heading"><h2 id="correspondence-heading">Activity Log</h2>
          {sourceActivity&&<p className="page-note"><a href={'#organization/'+id}>Show All Activity</a></p>}<ResourceState resource={activities}/>
          <CorrespondenceList items={activities.data?.results||[]} shared={shared} onChanged={refresh}/>
          {activities.data?.count===0&&<div className="empty bordered">No activity yet. Log the first reach-out.</div>}
          <Pagination page={page} next={!!activities.data?.next} previous={!!activities.data?.previous} change={setPage}/></section>
        <Contacts organization={id} shared={shared}/>
      </div>
      <aside className="record-aside">
        <section><h2>Details</h2><dl className="record-details">{facts.filter(([,value])=>value).map(([label,value])=><div key={label}><dt>{label}</dt><dd className="preserve-text">{label==='Website'&&/^https?:\/\//i.test(value)?<a href={value} target="_blank" rel="noopener noreferrer">{value.replace(/^https?:\/\//i,'').replace(/\/$/,'')}</a>:value}</dd></div>)}</dl></section>
        <section><h2>Outreach</h2><dl className="record-details">{outreach.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl><LegacyFields fields={Object.fromEntries(Object.entries(o.legacy_fields||{}).filter(([key])=>!WORKBOOK_COLUMNS.has(key)))}/></section>
        <section><h2>Open Next Steps</h2><ResourceState resource={steps}/><NextSteps items={steps.data?.results||[]} shared={shared} onChanged={refresh}/>{steps.data?.count===0&&<p className="muted">No open next steps</p>}</section>
        {!!sources.data?.length&&<details><summary>Import Sources</summary><ul className="overview-list">{sources.data.map((source,i)=><li key={i}><span>{source.source} · {source.external_id}</span><span className="muted">Row {source.row_number} · {time(source.imported_at)}</span></li>)}</ul></details>}
      </aside>
    </div>
    {editing&&<OrganizationForm organization={o} shared={shared} close={()=>setEditing(false)} saved={()=>{setEditing(false);org.reload();setNotice('Organization saved.');}}/>}
    {logging&&<CorrespondenceForm organization={id} shared={shared} close={()=>setLogging(false)} saved={()=>{setLogging(false);setPage(1);refresh();setNotice('Activity saved.');}}/>}
  </>}</>;
}
