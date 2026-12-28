import {useState} from 'react';
import {api} from './api';
import {Feedback,Modal,ResourceState,message,useResource} from './ui';
import {Select} from './controls';

type WorkbookName={name:string;lead:number;support:number;activities:number;linked_user:{id:number;name:string}|null;suggested_user:number|null};
type Account={id:number;name:string};
type Changes={lead:number;support:number;activities:number};

// People named in the Commercial Workbook (Lead, Support, Activity Log Owner), linked to their CRM accounts by an administrator.
export function WorkbookNames() {
  const names=useResource<WorkbookName[]>('/api/admin/workbook-names/');const accounts=useResource<Account[]>('/api/users/');
  const [choice,setChoice]=useState<Record<string,string>>({});const [preview,setPreview]=useState<{name:string;user:number;userName:string;changes:Changes}|null>(null);
  const [error,setError]=useState('');const [notice,setNotice]=useState('');const [busy,setBusy]=useState(false);
  const selected=(row:WorkbookName)=>choice[row.name]??(row.suggested_user?String(row.suggested_user):'');
  async function review(row:WorkbookName){setBusy(true);setError('');setNotice('');try{const user=Number(selected(row));const result=await api<{user:string;changes:Changes}>('/api/admin/workbook-names/link/','POST',{name:row.name,user});setPreview({name:row.name,user,userName:result.user,changes:result.changes});}catch(e){setError(message(e));}finally{setBusy(false);}}
  async function link(){if(!preview)return;setBusy(true);setError('');try{await api('/api/admin/workbook-names/link/','POST',{name:preview.name,user:preview.user,apply:true});setNotice(preview.name+' is linked to '+preview.userName+'.');setPreview(null);names.reload();}catch(e){setError(message(e));}finally{setBusy(false);}}
  async function unlink(row:WorkbookName){setBusy(true);setError('');setNotice('');try{await api('/api/admin/workbook-names/unlink/','POST',{name:row.name});setNotice(row.name+' is no longer linked; its records show the workbook name again.');names.reload();}catch(e){setError(message(e));}finally{setBusy(false);}}
  const plural=(n:number,one:string,many:string)=>n+' '+(n===1?one:many);
  return <section className="detail-section" aria-labelledby="workbook-names-heading"><div className="section-heading"><h2 id="workbook-names-heading">Workbook Names</h2><span className="muted">Link each person named in the Commercial Workbook to their account</span></div>
    <Feedback>{error}</Feedback><Feedback success>{notice}</Feedback><ResourceState resource={names}/>
    <div className="table-wrap" tabIndex={0}><table><thead><tr><th>Workbook Name</th><th>Lead On</th><th>Support On</th><th>Activities</th><th>Account</th><th>Actions</th></tr></thead>
      <tbody>{names.data?.map(row=><tr key={row.name}><td><strong>{row.name}</strong></td><td>{row.lead.toLocaleString()}</td><td>{row.support.toLocaleString()}</td><td>{row.activities.toLocaleString()}</td>
        <td>{row.linked_user?row.linked_user.name:<Select aria-label={'Account for '+row.name} value={selected(row)} onChange={v=>setChoice(c=>({...c,[row.name]:v}))}><option value="">Choose an account</option>{accounts.data?.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</Select>}</td>
        <td>{row.linked_user?<button className="table-button" disabled={busy} onClick={()=>void unlink(row)}>Unlink</button>:<button className="table-button" disabled={busy||!selected(row)} onClick={()=>void review(row)}>Review Link</button>}</td></tr>)}</tbody></table>
      {names.data?.length===0&&<p className="empty">No workbook names to link</p>}</div>
    {preview&&<Modal title="Link Workbook Name" close={()=>setPreview(null)}><div className="stack"><p>Link <strong>{preview.name}</strong> to <strong>{preview.userName}</strong>?</p>
      <ul><li>Lead on {plural(preview.changes.lead,'record','records')} with no lead yet</li><li>Support on {plural(preview.changes.support,'record','records')}</li><li>Credited with {plural(preview.changes.activities,'activity','activities')}</li></ul>
      <p className="muted">Records keep the workbook name, and future imports use this link. Unlink reverses these changes.</p>
      <div className="form-actions"><button onClick={()=>setPreview(null)}>Cancel</button><button className="primary" disabled={busy} onClick={()=>void link()}>{busy?'Linking…':'Link'}</button></div></div></Modal>}
  </section>;
}
