import type {Activity} from './api';
import type {Shared} from './types';
import {typeName} from './copy';
import {ReportBody} from './dashboard';
import {date,time} from './ui';
export {CorrespondenceForm} from './forms';

// The chain of activity with one organization: newest first, each item with its type, date, who was involved and notes.
export function CorrespondenceList({items,shared,onChanged}:{items:Activity[];shared:Shared;onChanged:()=>void}) {
  return <ol className="activity-list correspondence-list">{items.map(a=><li key={a.id} id={'activity-'+a.id}>
    <div className={'activity-mark type-'+a.activity_type} aria-hidden="true">{typeName(a.activity_type).charAt(0)}</div>
    <div className="activity-body">
      <div className="activity-heading"><strong>{typeName(a.activity_type)}{a.participant_names.length?' · '+a.participant_names.join(', '):a.contact_name?' · '+a.contact_name:''}</strong><time dateTime={a.occurred_at}>{a.date_only?date(a.occurred_at):time(a.occurred_at)}</time></div>
      <p className="muted">{a.direction==='inbound'?'Inbound':a.direction==='mutual'?'Mutual':'Outbound'} · {a.performer_name}</p>
      <ReportBody activity={a} shared={shared} onChanged={onChanged}/>
    </div></li>)}</ol>;
}
