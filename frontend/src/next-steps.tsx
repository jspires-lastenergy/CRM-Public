import {useState} from 'react';
import {api} from './api';
import type {NextAction,Shared} from './types';
import {Feedback,date,message} from './ui';
import {NextStepForm} from './forms';

// Next steps belong to activity reports; this component never creates a separate action.
export function NextSteps({items,shared,onChanged,showOrganization=false}:{items:NextAction[];shared:Shared;onChanged:()=>void;showOrganization?:boolean}) {
  const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [editing,setEditing]=useState<NextAction|null>(null);const [done,setDone]=useState<NextAction|null>(null);
  async function update(item:NextAction,status:'completed'|'open'){setBusy(true);setError('');try{const result=await api<NextAction>('/api/actions/'+item.id+'/','PATCH',{status,version:item.version});setDone(status==='completed'?result:null);onChanged();}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <><Feedback>{error}</Feedback><Feedback success>{done&&<span className="undo-notice">Completed “{done.title}”.<button type="button" className="link-button" disabled={busy} onClick={()=>void update(done,'open')}>Undo</button></span>}</Feedback><ul className="next-step-list">{items.map(item=><li key={item.id}>
    <div>{showOrganization?<a href={'#organization/'+item.organization+(item.activity?'?activity='+item.activity:'')}>{item.title}</a>:<strong>{item.title}</strong>}
      <span className={item.is_overdue?'overdue-text':'muted'}>{showOrganization?item.organization_name+' · ':''}{item.assigned_to_name} · Due {date(item.due_date)} · <span className="capitalize">{item.status}</span>{item.is_overdue?' · Overdue':''}</span>
    </div>{shared.canWrite&&<div className="heading-actions">{item.status==='open'&&<button className="table-button" disabled={busy} aria-label={'Complete '+item.title} onClick={()=>void update(item,'completed')}>Complete</button>}<button className="table-button" disabled={busy} aria-label={'Edit '+item.title} onClick={()=>setEditing(item)}>Edit</button></div>}
  </li>)}</ul>{editing&&<NextStepForm action={editing} shared={shared} close={()=>setEditing(null)} saved={()=>{setEditing(null);onChanged();}}/>}</>;
}
