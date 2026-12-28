import {useState} from 'react';
import type {Activity} from './api';
import type {Shared} from './types';
import {typeName} from './copy';
import {NextSteps} from './next-steps';
import {DeliveryStatus} from './gmail';
import {Feedback,ResourceState,time,date,useResource} from './ui';
import {ActivityEditForm,CorrespondenceForm} from './forms';
import {DeleteButton} from './deletion';
import {Select} from './controls';
import {FunnelBars,GroupedColumns,SERIES,StatTiles} from './charts';

type ActivityTotal={id:number|null;name:string;calls:number;meetings:number;emails:number;messages:number;total:number};
// The workbook Dashboard's "Who has done what" row for one lead (or the Team total).
type OwnerSummary={name:string;accounts:number;calls:number;meetings:number;emails:number;messages:number;touches:number;reached_out:number;replied:number;met:number;in_play:number;stale:number;overdue:number};
type Data={trends:{headline:{touches:number;reached:number;dialogue:number;meetings:number};weeks:{week_start:string;touches:number;new_counterparties:number;meetings:number}[]};stage_entity:string;stage_record_type:string;owner_summary:OwnerSummary[];tracked_records:number;record_types:Record<string,number>;owner_rollup:{id:number|null;name:string;total:number;by_stage:Record<string,number>}[];activity_rollup:ActivityTotal[];as_of:string;stale_days:number;organizations:number;calls:number;meetings:number;emails:number;messages:number;by_stage:{key:string;name:string;count:number}[];recent:Activity[];stale_count:number;stale:{id:string;name:string;owner_name:string;reason:string}[]};

// One table for who owns what and who has done what: activity columns follow the Period picker.
const OWNER_COLUMNS:[Exclude<keyof OwnerSummary,'name'>,string][]=[['accounts','Accounts Owned'],['calls','Calls'],['meetings','Meetings'],['emails','Emails'],['messages','Messages'],['touches','Touches'],
  ['reached_out','Reached Out'],['replied','Got a Reply'],['met','Had a Meeting'],['in_play','Deals in Play'],['stale','Stale'],['overdue','Overdue']];

export function LegacyFields({fields}:{fields:Record<string,string>}) {
  return Object.keys(fields).length?<details className="legacy-fields"><summary>Legacy Source Fields ({Object.keys(fields).length})</summary><dl>{Object.entries(fields).map(([key,value])=><div key={key}><dt>{key}</dt><dd>{value||'—'}</dd></div>)}</dl></details>:null;
}

export function ReportBody({activity:a,shared,onChanged}:{activity:Activity;shared:Shared;onChanged:()=>void}) {
  const [editing,setEditing]=useState(false);
  return <>{a.milestone&&<p><strong>Milestone:</strong> {a.milestone}</p>}{a.related_activity&&<p><strong>Related Earlier Activity:</strong> <a href={'#organization/'+a.organization+'?activity='+a.related_activity}>{typeName(a.related_activity_summary?.activity_type||'note')} · {a.related_activity_summary?time(a.related_activity_summary.occurred_at):'View Source'}</a></p>}<p>{a.notes}</p>{!!a.attached_emails?.length&&<div><strong>Attached Emails</strong><ul>{a.attached_emails.map(email=><li key={email.id}>{shared.canWrite&&(email.uploaded_by===shared.user.id||shared.user.capabilities.includes('user.manage'))?<a href={'#emails/'+email.id}>{email.subject}</a>:email.subject}<span className="muted"> · {email.sender} · {time(email.occurred_at)}</span></li>)}</ul></div>}{!!a.subsequent_activities?.length&&<p><strong>Linked Later Activity:</strong> {a.subsequent_activities.map(item=><a className="related-activity-link" key={item.id} href={'#organization/'+a.organization+'?activity='+item.id}>{typeName(item.activity_type)} · {time(item.occurred_at)}</a>)}</p>}{!!a.participant_names.length&&<p><strong>External Attendees:</strong> {a.participant_names.join(', ')}</p>}{!!a.internal_attendee_names.length&&<p><strong>Internal Attendees:</strong> {a.internal_attendee_names.join(', ')}</p>}{a.next_steps&&!a.follow_up_items?.length&&<p><strong>Next Step Agreed:</strong> {a.next_steps}</p>}{!!a.attachments.length&&<ul>{a.attachments.map(file=><li key={file.id}><a href={'/api/attachments/'+file.id+'/'}>{file.filename}</a> <span className="muted">({Math.ceil(file.size/1024)} KB)</span></li>)}</ul>}<DeliveryStatus activity={a} onChanged={onChanged}/><div className="activity-actions">{shared.canWrite&&<button className="link-button activity-edit" onClick={()=>setEditing(true)}>Edit</button>}<DeleteButton kind="activity" id={a.id} createdBy={a.author} shared={shared} onDeleted={onChanged} className="link-button activity-delete"/></div>{!!a.follow_up_items?.length&&<div className="activity-follow-ups"><strong>Next Steps</strong><NextSteps items={a.follow_up_items} shared={shared} onChanged={onChanged}/></div>}<LegacyFields fields={a.legacy_fields}/>{editing&&<ActivityEditForm activity={a} close={()=>setEditing(false)} saved={()=>{setEditing(false);onChanged();}}/>}</>;
}

function CountCell({value,total=false}:{value:number;total?:boolean}) {
  return <td className={'dashboard-number'+(value===0?' zero-count':'')}>{total?<strong>{value.toLocaleString()}</strong>:value.toLocaleString()}</td>;
}

const WEEK=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',timeZone:'UTC'});
export function Dashboard({shared}:{shared:Shared}) {
  const scope='team';const [days,setDays]=useState('30');const [stageType,setStageType]=useState('Offtake');
  const resource=useResource<Data>('/api/dashboard/?'+new URLSearchParams({days,scope,stage_record_type:stageType}),{keep:true});const data=resource.data;
  const [logging,setLogging]=useState(false);const [notice,setNotice]=useState('');
  const activityLink='#activity-log?'+new URLSearchParams({scope,days});const touchesLink='#activity-log?'+new URLSearchParams({scope,days,activity_type:'touches'});
  return <><div className="page-heading"><h1>Dashboard</h1><div className="heading-actions">{shared.canWrite&&<button className="primary" onClick={()=>setLogging(true)}>+ Log Activity</button>}</div></div><Feedback success>{notice}</Feedback><ResourceState resource={resource}/>
    {logging&&<CorrespondenceForm shared={shared} close={()=>setLogging(false)} saved={()=>{setLogging(false);setNotice('Activity saved.');resource.reload();}}/>}
    {data&&<><div className="dashboard-filters"><p className="dashboard-context">As of {date(data.as_of)}</p><Select label="Period" className="dashboard-period" aria-label="Activity Period" value={days} onChange={v=>setDays(v)}><option value="7">Last 7 Days</option><option value="30">Last 30 Days</option><option value="90">Last 90 Days</option><option value="all">All Time</option></Select></div>
      <section aria-label="Outreach at a Glance" className="dashboard-glance" aria-busy={resource.loading}>
        <StatTiles items={[{label:'Touches',value:data.trends.headline.touches,href:touchesLink},{label:'Counterparties Reached',value:data.trends.headline.reached},{label:'Two-Way Dialogue',value:data.trends.headline.dialogue},{label:'Meetings Held',value:data.trends.headline.meetings,emphasis:true},{label:'Overdue Follow-Ups',value:data.owner_summary.find(r=>r.name==='Team')?.overdue||0,href:'#deal-tracker?follow_up=overdue'}]}/>
        <div className="dashboard-charts"><GroupedColumns title="Week over Week" caption="Touches, new counterparties and meetings held in each of the last eight weeks" series={[{key:'touches',label:'Touches',color:SERIES.touches},{key:'new_counterparties',label:'New Counterparties',color:SERIES.newCounterparties},{key:'meetings',label:'Meetings Held',color:SERIES.meetings}]} rows={data.trends.weeks.map(w=>({label:WEEK.format(new Date(w.week_start)),detail:'Week of '+WEEK.format(new Date(w.week_start)),values:{touches:w.touches,new_counterparties:w.new_counterparties,meetings:w.meetings}}))}/>
          <FunnelBars title="Outreach Funnel" caption="Organizations that reached each outreach milestone in the period" rows={[['Reached Out','reached_out'],['Got a Reply','replied'],['Had a Meeting','met'],['NDA','nda'],['Site Screen','site_screen']].map(([label,key])=>({label,value:Number((data.owner_summary.find(r=>r.name==='Team') as unknown as Record<string,number>|undefined)?.[key]||0)}))}/></div>
      </section>
      <section className="dashboard-sheet" aria-labelledby="pipeline-heading"><div className="section-heading"><h2 id="pipeline-heading">{stageType==='all'?'Organizations':stageType+' Deals'} by Stage and Lead</h2><Select label="Record Type" className="dashboard-period" aria-label="Record Type for Stage Table" value={stageType} onChange={v=>setStageType(v)}>{[...new Set(['Offtake',...Object.keys(data.record_types).filter(t=>t!=='Not Set')])].map(t=><option key={t} value={t}>{t}</option>)}<option value="all">All Types</option></Select></div>
        <div className="table-wrap" tabIndex={0} aria-busy={resource.loading}><table className="dashboard-sheet-table dashboard-stage-table"><caption className="sr-only">Team Stage and Lead Overview</caption><thead><tr><th scope="col">Stage</th>{data.owner_rollup.map(owner=><th scope="col" key={owner.name}>{owner.name}</th>)}<th scope="col" className="dashboard-number">Total</th></tr></thead>
          <tbody>{[...data.by_stage].sort((a,b)=>Number(a.key==='unclassified')-Number(b.key==='unclassified')).map(stage=><tr key={stage.key}><th scope="row">{stage.name}</th>{data.owner_rollup.map(owner=><CountCell key={owner.name} value={owner.by_stage[stage.key]||0}/>)}<CountCell value={stage.count} total/></tr>)}</tbody>
          <tfoot><tr><th scope="row">Total</th>{data.owner_rollup.map(owner=><CountCell key={owner.name} value={owner.total} total/>)}<CountCell value={data.tracked_records} total/></tr></tfoot>
        </table></div>
        <div className="dashboard-sheet-note"><div className="portfolio-links">{Object.entries(data.record_types).map(([type,count])=><a key={type} href={'#deal-tracker?'+new URLSearchParams({scope,record_type:type==='Not Set'?'none':type})}>{type}: {count.toLocaleString()}</a>)}</div></div>
      </section>
      <section className="dashboard-sheet" aria-labelledby="owner-summary-heading"><div className="section-heading"><h2 id="owner-summary-heading">Who Has Done What</h2></div>
        <div className="table-wrap" tabIndex={0} aria-busy={resource.loading}><table className="dashboard-sheet-table dashboard-owner-table"><caption className="sr-only">Accounts, Activity in the Selected Period, and Outreach by Lead</caption><thead><tr><th scope="col">Owner</th>{OWNER_COLUMNS.map(([,h])=><th scope="col" key={h}>{h}</th>)}</tr></thead>
          <tbody>{data.owner_summary.filter(r=>r.name!=='Team').map(r=><tr key={r.name}><th scope="row">{r.name}</th>{OWNER_COLUMNS.map(([key])=><CountCell key={key} value={r[key]}/>)}</tr>)}</tbody>
          <tfoot>{data.owner_summary.filter(r=>r.name==='Team').map(r=><tr key="team"><th scope="row">Team</th>{OWNER_COLUMNS.map(([key])=><CountCell key={key} value={r[key]} total/>)}</tr>)}</tfoot></table></div>
        <div className="dashboard-sheet-note"><span className="muted">Calls to Touches count the Activity Log in the period (Touches also include intros and prior records); Reached Out to Had a Meeting count accounts that reached that milestone in the period; the other columns count each lead's accounts as they stand.</span><a href={activityLink}>View Activity Log</a></div>
      </section>
      <details className="dashboard-secondary"><summary>Recent Activity</summary><ul className="overview-list">{data.recent.slice(0,5).map(activity=><li key={activity.id}><a href={'#organization/'+activity.organization+'?activity='+activity.id}>{activity.organization_name} · {typeName(activity.activity_type)}</a><span className="muted">{activity.performer_name} · {activity.date_only?date(activity.occurred_at):time(activity.occurred_at)}</span></li>)}</ul>{!data.recent.length&&<p className="muted">No activity in this period</p>}<a href={activityLink}>View Activity Log</a></details>
    </>}
  </>;
}
