import {Fragment,useState} from 'react';
import type {Activity} from './api';
import type {Shared} from './types';
import {Feedback,LoadMore,ResourceState,time,date,useScrollingList} from './ui';
import {CorrespondenceForm} from './forms';
import {typeName,milestoneNumber,CORRESPONDENCE_TYPES} from './copy';
import {ReportBody} from './dashboard';
import {GmailSettings} from './gmail';
import {Select} from './controls';

// The Commercial Workbook's Activity Log: one row per entry; the full record (with Edit and Delete) opens beneath its row.
export function Activities({shared,query=''}:{shared:Shared;query?:string}) {
  const [adding,setAdding]=useState(false);const [notice,setNotice]=useState('');
  const initial=new URLSearchParams(query);const [days,setDays]=useState(initial.get('days')||'all');const [search,setSearch]=useState(initial.get('q')||'');
  const [scope,setScope]=useState(initial.get('scope')||'team');const [kind,setKind]=useState(initial.get('activity_type')||'');const [open,setOpen]=useState('');
  const list=useScrollingList<Activity>('/api/activities/?'+new URLSearchParams({activity_type:kind,days,scope,q:search}));
  return <><div className="page-heading"><h1>Activity Log</h1>{shared.canWrite&&<button className="primary" onClick={()=>setAdding(true)}>+ Log Activity</button>}</div><Feedback success>{notice}</Feedback>
    {shared.canWrite&&<GmailSettings/>}<section className="detail-section"><div className="filter-bar activity-log-filters"><label className="search-label">Search<input type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Counterparty, Account ID, owner or summary"/></label><Select label="Scope" value={scope} onChange={v=>setScope(v)}><option value="team">Team</option><option value="mine">Personal</option></Select><Select label="Period" aria-label="Activity Period" value={days} onChange={v=>setDays(v)}><option value="all">All Time</option><option value="7">Last 7 Days</option><option value="30">Last 30 Days</option><option value="90">Last 90 Days</option></Select><Select label="Channel" aria-label="Channel" value={kind} onChange={v=>setKind(v)}><option value="">All Channels</option><option value="touches">All Touches (No Notes)</option>{CORRESPONDENCE_TYPES.map(([key,name])=><option key={key} value={key}>{name}</option>)}</Select></div>
      <ResourceState resource={list}/><div className="table-wrap scrolling-table" tabIndex={0} aria-busy={list.loading}><table className="crm-data-table activity-log-table"><thead><tr>{['Date','Account ID','Counterparty','Owner','Contact','Channel','Milestone','Ms #','Summary / Outcome','Next Step Agreed'].map(h=><th key={h} scope="col">{h}</th>)}<th scope="col"><span className="sr-only">Details</span></th></tr></thead>
      <tbody>{list.items.map(a=><Fragment key={a.id}><tr>
        <td className="date-cell">{a.date_only?date(a.occurred_at):time(a.occurred_at)}</td><td className="date-cell">{a.organization_tracker_id}</td><td><a href={'#organization/'+a.organization}>{a.organization_name}</a></td>
        <td>{a.performer_name}</td><td>{a.participant_names.join(', ')||a.contact_name||'—'}</td><td>{typeName(a.activity_type)}</td><td>{a.milestone||'—'}</td><td className="number-cell">{milestoneNumber(a.milestone)??0}</td>
        <td className="text-cell"><span className="clamp" title={a.notes}>{a.notes}</span></td><td className="text-cell">{a.next_steps?<span className="clamp" title={a.next_steps}>{a.next_steps}</span>:'—'}</td>
        <td><button className="link-button" aria-expanded={open===a.id} onClick={()=>setOpen(open===a.id?'':a.id)}>{open===a.id?'Hide':'View'}</button></td></tr>
        {open===a.id&&<tr className="activity-log-detail"><td colSpan={11}><ReportBody activity={a} shared={shared} onChanged={list.reload}/></td></tr>}</Fragment>)}</tbody></table>{list.count===0&&<div className="empty">No activity matches</div>}<LoadMore list={list} label="Activities"/></div></section>
    {adding&&<CorrespondenceForm shared={shared} close={()=>setAdding(false)} saved={()=>{setAdding(false);setNotice('Activity saved.');list.reload();}}/>}
  </>;
}
