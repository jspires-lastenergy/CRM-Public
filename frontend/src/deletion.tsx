import {useState} from 'react';
import {api} from './api';
import type {Shared} from './types';
import {Feedback,Modal,ResourceState,message,time,useResource} from './ui';

type Kind='organization'|'opportunity'|'contact'|'activity';
type Counts={contacts?:number;opportunities?:number;activities?:number;next_steps?:number};
const NOUNS:[keyof Counts,string,string][]=[['contacts','contact','contacts'],['opportunities','opportunity','opportunities'],['activities','activity','activities'],['next_steps','next step','next steps']];
const KIND_NAMES:Record<Kind,string>={organization:'Organization',opportunity:'Opportunity',contact:'Contact',activity:'Activity'};
const describe=(counts:Counts)=>NOUNS.filter(([key])=>counts[key]).map(([key,one,many])=>counts[key]+' '+(counts[key]===1?one:many));
export const isAdmin=(shared:Shared)=>shared.user.capabilities.includes('user.manage');

// Shown to the record's creator and to administrators. Deletion is recoverable by an administrator.
export function DeleteButton({kind,id,createdBy,shared,onDeleted,className='danger-button'}:{kind:Kind;id:string;createdBy:number|null;shared:Shared;onDeleted:()=>void;className?:string}) {
  const [open,setOpen]=useState(false);
  if(!shared.canWrite||!(isAdmin(shared)||createdBy===shared.user.id))return null;
  return <><button type="button" className={className} onClick={()=>setOpen(true)}>Delete</button>{open&&<ConfirmDelete kind={kind} id={id} close={()=>setOpen(false)} onDeleted={()=>{setOpen(false);onDeleted();}}/>}</>;
}

function ConfirmDelete({kind,id,close,onDeleted}:{kind:Kind;id:string;close:()=>void;onDeleted:()=>void}) {
  const preview=useResource<{label:string;counts:Counts;allowed:boolean}>('/api/deletions/preview/?'+new URLSearchParams({kind,id}));
  const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  async function confirm(){setBusy(true);setError('');try{await api('/api/deletions/','POST',{kind,id});onDeleted();}catch(e){setError(message(e));setBusy(false);}}
  const also=preview.data?describe(preview.data.counts):[];
  return <Modal title={'Delete '+KIND_NAMES[kind]+'?'} close={close}><div className="stack"><ResourceState resource={preview}/><Feedback>{error}</Feedback>
    {preview.data&&<><p><strong>{preview.data.label}</strong> will be removed from every list, page and report.</p>
      {also.length>0&&<p>This also deletes {also.join(', ')}.</p>}
      <p className="muted">An administrator can restore it from Recently Deleted.</p></>}
    <div className="form-actions"><button type="button" onClick={close} disabled={busy}>Cancel</button><button type="button" className="danger-primary" disabled={busy||!preview.data?.allowed} onClick={()=>void confirm()}>{busy?'Deleting…':'Delete'}</button></div>
  </div></Modal>;
}

type Batch={id:string;kind:Kind;label:string;organization_name:string;counts:Counts;deleted_by:string;deleted_at:string};
export function RecentlyDeleted() {
  const batches=useResource<Batch[]>('/api/deletions/');const [busy,setBusy]=useState('');const [error,setError]=useState('');const [notice,setNotice]=useState('');
  async function restore(batch:Batch){setBusy(batch.id);setError('');setNotice('');try{await api('/api/deletions/'+batch.id+'/restore/','POST');setNotice('Restored “'+batch.label+'”.');batches.reload();}catch(e){setError(message(e));}finally{setBusy('');}}
  return <><a className="back-link" href="#access">← Manage Access</a><div className="page-heading"><h1>Recently Deleted</h1></div><Feedback>{error}</Feedback><Feedback success>{notice}</Feedback><ResourceState resource={batches}/>
    <div className="table-wrap" tabIndex={0}><table className="crm-data-table"><thead><tr><th>Record</th><th>Organization</th><th>Also Deleted</th><th>Deleted</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>
      {batches.data?.map(b=><tr key={b.id}><td><strong>{b.label}</strong><span className="cell-secondary">{KIND_NAMES[b.kind]}</span></td><td>{b.kind==='organization'?'—':b.organization_name}</td><td>{describe(b.counts).join(', ')||'—'}</td><td className="date-cell">{time(b.deleted_at)}<span className="cell-secondary">{b.deleted_by}</span></td><td><button className="table-button" disabled={!!busy} onClick={()=>void restore(b)}>{busy===b.id?'Restoring…':'Restore'}</button></td></tr>)}
    </tbody></table>{batches.data?.length===0&&<div className="empty">Nothing has been deleted</div>}</div></>;
}
