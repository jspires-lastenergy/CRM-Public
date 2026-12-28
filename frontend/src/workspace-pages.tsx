import {CORRESPONDENCE_TYPES} from './copy';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import {api,type Page} from './api';
import type {Shared} from './types';
import {MilestoneField,OrganizationPicker} from './forms';
import {Feedback,Modal,Pagination,ResourceState,time,message,useResource} from './ui';
import {WorkbookReview,type WorkbookBatch} from './workbook-import';
import {Changes,PossibleMatches,type Change,type Match} from './import-review';
import {LegacyFields} from './dashboard';
import {Select} from './controls';
import {ImportSteps,ImportBar,ResultCounts,type ImportStage} from './import-steps';

type ImportRow={row:number;name:string;owner_name:string;website:string;source_id:string;action:'create'|'update'|'skip'|'error';messages:string[];unmapped_fields?:Record<string,string>;match?:Match|null;changes?:Record<string,Change>};
type Batch={id:string;entity:Entity;filename:string;source:string;headers:string[];sample:string[][];row_count:number;mapping:{columns?:Record<string,string[]>;default_owner?:number;separate?:number[]};plan:ImportRow[];status:string;result_count:number};
type Entity='organizations'|'contacts'|'activities';
type TableBatch=Batch&{format:'table';sheets:string[];worksheet:string;header_row:number;detected_entity:Entity;remembered?:boolean};
type Upload=TableBatch|(WorkbookBatch&{format:'commercial_workbook'})|{format:'choose_sheet';filename:string;sheets:string[]};
type Send=(options?:{entity?:string;worksheet?:string})=>Promise<void>;
const ENTITIES:[Entity,string][]=[['organizations','Deal Tracker'],['contacts','Contacts'],['activities','Activity Log']];
const FIELDS:Record<Entity,[string,string][]>={
  organizations:[['name','Organization Name *'],['website','Website'],['record_type','Record Type'],['lead','Lead (Name or Email)'],['stage','Stage'],['segment','Segment'],['subsegment','Subsegment'],['market','Market'],['tier','Tier'],['instrument','Instrument'],['project_site','Project / Site'],['next_step','Next Step'],['follow_up_date','Reply Due'],['locations','Locations'],['notes','Notes / Key Blocker'],['owner_email','Owner Email'],['source_id','Source Record ID']],
  contacts:[['organization','Organization Name / ID *'],['name','Contact Name *'],['job_title','Title'],['email','Email'],['phone','Phone'],['email_basis','Email Basis'],['email_verification','Email Verification'],['email_confidence','Email Confidence'],['phone_basis','Phone Basis'],['phone_verification','Phone Verification'],['phone_confidence','Phone Confidence'],['location','Location'],['notes','Notes'],['source_id','Source Record ID']],
  activities:[['organization','Organization Name / ID *'],['contact_email','Primary Contact Email'],['participant_emails','Attendee Emails (Semicolon Separated)'],['activity_type','Type: Call / Meeting / Email / Note *'],['occurred_at','Date and Time with Timezone *'],['direction','Direction: Inbound / Outbound / Mutual'],['notes','Notes *'],['next_steps','Next Steps'],['source_id','Source Record ID']],
};
export const EMAIL_STAGING='Email Staging';
export function DataTransfer({shared}:{shared:Shared}) {
  const [file,setFile]=useState<File|null>(null);const [source,setSource]=useState('');const [result,setResult]=useState<Upload|null>(null);const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [dragging,setDragging]=useState(false);
  const [stage,setStage]=useState<ImportStage>('choose');const picker=useRef<HTMLInputElement>(null);
  const read=async(chosen:File|null,options:{entity?:string;worksheet?:string}={})=>{if(!chosen)return;const data=new FormData();data.append('file',chosen);if(source.trim())data.append('source',source.trim());if(options.entity)data.append('entity',options.entity);if(options.worksheet)data.append('worksheet',options.worksheet);
    setBusy(true);setError('');try{setResult(await api<Upload>('/api/imports/upload/','POST',data));}catch(e){setError(message(e));setResult(null);}finally{setBusy(false);}};
  const send:Send=options=>read(file,options);
  // Choosing a file reads it straight away; there is no separate Read step.
  function choose(chosen:File|null){setFile(chosen);setResult(null);setStage(chosen?'check':'choose');void read(chosen);}
  function restart(){setFile(null);setResult(null);setError('');setStage('choose');if(picker.current)picker.current.value='';}
  const report=useCallback((next:ImportStage)=>setStage(next),[]);
  const size=(bytes:number)=>bytes<1024*1024?Math.max(1,Math.round(bytes/1024))+' KB':(bytes/1024/1024).toFixed(1)+' MB';
  return <><div className="page-heading"><h1>Data Transfer</h1></div>
    <section className="detail-section export-utility"><h2>Export</h2><p className="muted">The Commercial Workbook workbook with the CRM's current records: the same tabs, formatting, formulas and dropdowns. Edit it in Excel and upload it here to apply the changes.</p><div className="export-links"><a className="button-link" href="/api/export/">Download Excel</a><a className="button-link" href="/api/export/backup/">Download Full Backup</a></div></section>
    <section className="detail-section import-flow" aria-labelledby="import-heading"><div className="section-heading"><h2 id="import-heading">Import</h2><ImportSteps stage={file?stage:'choose'}/></div>
      <Feedback>{error}</Feedback>
      {!file?<>
        <label className={'drop-zone'+(dragging?' dragging':'')} onDragOver={e=>{e.preventDefault();setDragging(true);}} onDragLeave={()=>setDragging(false)} onDrop={e=>{e.preventDefault();setDragging(false);choose(e.dataTransfer.files?.[0]||null);}}>
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 15V4m0 0-4 4m4-4 4 4M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3"/></svg>
          <span className="drop-title">Drop a file here or <span className="drop-link">choose a file</span></span>
          <span className="muted">The Commercial Workbook, or a single Deal Tracker, Contacts or Activity Log sheet. XLSX, CSV or TSV up to 10 MB.</span>
          <input ref={picker} className="sr-only" type="file" aria-label="Choose File to Import" accept=".csv,.tsv,.xlsx" onChange={e=>choose(e.target.files?.[0]||null)}/>
        </label>
        <details className="import-section"><summary>Source Name <span className="muted">Optional. Defaults to the file name</span></summary><label className="source-name">Source Name<input value={source} onChange={e=>setSource(e.target.value)} placeholder="e.g. Commercial Master" maxLength={100}/></label></details>
      </>:<div className="import-file"><div><strong>{file.name}</strong><span className="muted">{size(file.size)}{busy&&!result?' · Reading…':''}</span></div><button type="button" className="link-button" disabled={busy} onClick={restart}>Choose Another File</button></div>}
      {result?.format==='choose_sheet'&&<div className="filter-bar compact"><p>{result.filename} has several sheets. Choose the one to import.</p><Select label="Worksheet" defaultValue="" disabled={busy} onChange={v=>void send({worksheet:v})}><option value="" disabled>Choose a Worksheet</option>{result.sheets.map(name=><option key={name} value={name}>{name}</option>)}</Select></div>}
      {result?.format==='commercial_workbook'&&<WorkbookReview key={result.id} shared={shared} initial={result} onStage={report}/>}
      {result?.format==='table'&&<TableReview key={result.id} shared={shared} initial={result} send={send} busy={busy} onStage={report}/>}
    </section>
  </>;
}
function TableReview({shared,initial,send,busy:reading,onStage}:{shared:Shared;initial:TableBatch;send:Send;busy:boolean;onStage:(stage:ImportStage)=>void}) {
  const [reviewPage,setReviewPage]=useState(1);const [batch,setBatch]=useState<Batch>(initial);const [mapping,setMapping]=useState<Record<string,string[]>>(initial.mapping.columns||{});const [owner,setOwner]=useState(initial.mapping.default_owner||shared.user.id);const [separate,setSeparate]=useState<number[]>(initial.mapping.separate||[]);const [working,setBusy]=useState(false);const [error,setError]=useState('');
  const busy=working||reading;
  async function preview(){setBusy(true);setError('');try{setBatch(await api<Batch>('/api/imports/'+batch.id+'/preview/','POST',{mapping,default_owner:owner,separate}));}catch(e){setError(message(e));}finally{setBusy(false);}}
  async function commit(){setBusy(true);setError('');try{setBatch(await api<Batch>('/api/imports/'+batch.id+'/commit/','POST',{}));}catch(e){setError(message(e));}finally{setBusy(false);}}
  const create=batch.plan.filter(r=>r.action==='create').length;const update=batch.plan.filter(r=>r.action==='update').length;const skip=batch.plan.filter(r=>r.action==='skip').length;const invalid=batch.plan.filter(r=>r.action==='error').length;
  const clean=JSON.stringify(batch.mapping.columns)===JSON.stringify(mapping)&&Number(batch.mapping.default_owner)===owner&&JSON.stringify(batch.mapping.separate||[])===JSON.stringify(separate);
  const checked=batch.status==='previewed'||batch.status==='committed';
  const stage:ImportStage=batch.status==='committed'?'done':checked&&clean?'import':'check';
  useEffect(()=>onStage(stage),[stage,onStage]);
  const fieldOf=Object.fromEntries(Object.entries(mapping).flatMap(([field,columns])=>columns.map(c=>[c,field])));
  const missing=FIELDS[batch.entity].filter(([field,label])=>label.endsWith('*')&&!mapping[field]?.length).map(([,label])=>label.replace(' *',''));
  // Each source column picks one CRM field; several columns on one field are combined in file order.
  function choose(column:string,field:string){setMapping(m=>{const next:Record<string,string[]>={};for(const [key,columns] of Object.entries(m)){const kept=columns.filter(c=>c!==column);if(kept.length)next[key]=kept;}if(field)next[field]=batch.headers.filter(h=>h===column||next[field]?.includes(h));return next;});}
  const example=(i:number)=>batch.sample.map(row=>row[i]).find(Boolean)||'—';
  function download(){const cell=(v:unknown)=>{let text=String(v??'');if(/^[=+\-@\t\r]/.test(text))text="'"+text;return '"'+text.replaceAll('"','""')+'"';};const rows=[['Row','Record','Result','Details'],...batch.plan.map(r=>[r.row,r.name,r.action,r.messages.join(' ')])];const url=URL.createObjectURL(new Blob(['﻿'+rows.map(r=>r.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}));const link=document.createElement('a');link.href=url;link.download='import-review.csv';link.click();URL.revokeObjectURL(url);}
  const label=ENTITIES.find(([key])=>key===batch.entity)?.[1]||'Records';
  return <div className="import-review"><p className="muted import-meta">{batch.row_count.toLocaleString()} {batch.row_count===1?'Row':'Rows'} · Header Row {initial.header_row} · Source: {batch.source}</p><Feedback>{error}</Feedback>
    {batch.status!=='committed'&&<>
      <div className="filter-bar compact"><Select label="Import As" value={batch.entity} disabled={busy} onChange={v=>void send({entity:v,worksheet:initial.worksheet})}>{ENTITIES.map(([key,name])=><option key={key} value={key}>{name}{key===initial.detected_entity?' (Detected)':''}</option>)}</Select>
        {initial.sheets.length>1&&<Select label="Worksheet" value={initial.worksheet} disabled={busy} onChange={v=>void send({worksheet:v})}>{initial.sheets.map(name=><option key={name} value={name}>{name}</option>)}</Select>}
        <Select label="Owner for New Records" value={owner} onChange={v=>setOwner(Number(v))}>{shared.owners.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</Select></div>
      <details className="import-section" open={!checked||missing.length>0}><summary>Column Matching <span className="muted">{initial.remembered?'Reused from the last import with these columns':'Matched by column name'}</span></summary>
        <p className="muted">Change any that are wrong. Columns left as Source Detail are kept on each record. Choose the same field for several columns to combine them.{batch.entity!=='organizations'?' Organizations must already exist in the CRM.':''}</p>
        <div className="table-wrap" tabIndex={0}><table className="column-match"><thead><tr><th>Column in File</th><th>Example</th><th>CRM Field</th></tr></thead><tbody>{batch.headers.map((h,i)=><tr key={h}><td>{h}</td><td className="muted">{example(i)}</td><td><Select aria-label={'CRM field for '+h} value={fieldOf[h]||''} disabled={busy} onChange={v=>choose(h,v)}><option value="">Source Detail</option>{FIELDS[batch.entity].map(([field,label])=><option key={field} value={field}>{label}</option>)}</Select></td></tr>)}</tbody></table></div>
      </details>
      {missing.length>0&&<Feedback>Choose a column for: {missing.join(', ')}.</Feedback>}
      <PossibleMatches rows={batch.plan.filter(r=>r.match?.possible).map(r=>({key:r.row,name:r.name,match:r.match!}))} separate={separate} disabled={busy} toggle={(row,isNew)=>setSeparate(rows=>(isNew?[...rows,row]:rows.filter(r=>r!==row)).sort((a,b)=>a-b))}/>
    </>}
    {checked&&!!batch.plan.length&&<>
      <ResultCounts rows={[{label,create,update,skip,error:invalid}]}/>
      <details className="import-section" open={invalid>0}><summary>Each Row <span className="muted">{invalid?invalid+' with problems':'Row by row, with the fields that would change'}</span></summary>
        <div className="table-wrap" tabIndex={0}><table><thead><tr><th>Row</th><th>Record</th><th>Owner</th><th>Result</th><th>Details</th></tr></thead><tbody>{batch.plan.slice((reviewPage-1)*50,reviewPage*50).map(row=><tr key={row.row}><td>{row.row}</td><td>{row.name||'—'}</td><td>{row.owner_name}</td><td className={row.action==='error'?'overdue-text':'capitalize'}>{row.action}</td><td>{row.messages.join(' ')||(row.action==='update'?'':'Ready')}<Changes changes={row.changes}/>{row.action==='create'&&<LegacyFields fields={row.unmapped_fields||{}}/>}</td></tr>)}</tbody></table></div>
        <div className="section-heading"><Pagination page={reviewPage} next={reviewPage*50<batch.plan.length} previous={reviewPage>1} change={setReviewPage}/><button onClick={download}>Download Review CSV</button></div>
      </details>
    </>}
    <ImportBar stage={missing.length?'check':stage} busy={busy} ready={!missing.length} checked={checked} blocked={invalid>0} changes={create+update} resultCount={batch.result_count} recheck={()=>void preview()} commit={()=>void commit()} noun={(create+update).toLocaleString()+' '+(create+update===1?'Record':'Records')}/>
  </div>;
}
type EmailFile={id:string;filename:string;content_type:string;size:number};
type IntakeItem={id:string;owner_name:string;files:EmailFile[];reviewed_by:number|null;reviewed_by_name:string|null;reviewed_at:string|null;copy_of_name:string|null;copy_of_status:string|null;sender:string;subject:string;body:string;occurred_at:string;status:string;activity:string|null;next_action:string|null;organization:string|null;version:number;suggested_organizations?:{id:string;name:string}[];suggested_action?:{title:string;due_date:string}|null;people?:EmailPerson[]};
type EmailPerson={name:string;email:string;known:boolean};
// "Lane, Ada" → "Ada Lane"; with no name, "ada.lane@x.com" → "Ada Lane". Single-word addresses (info@, ada@) give no name.
function guessName(p:EmailPerson){
  if(p.name)return p.name.includes(',')?p.name.split(',').map(s=>s.trim()).reverse().join(' '):p.name;
  const local=p.email.split('@')[0];
  return /[._-]/.test(local)?local.split(/[._-]+/).filter(w=>/^[a-z]+$/i.test(w)).map(w=>w[0].toUpperCase()+w.slice(1).toLowerCase()).join(' '):'';
}
// Personal for everyone; administrators can also see the whole team's staged emails.
export function EmailStaging({shared}:{shared:Shared}) {
  const isAdmin=shared.user.capabilities.includes('user.manage');const [scope,setScope]=useState('mine');const team=isAdmin&&scope==='team';
  const [status,setStatus]=useState('pending');const [page,setPage]=useState(1);const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  const resource=useResource<Page<IntakeItem>>('/api/intake/?'+new URLSearchParams({status,scope:team?'team':'mine',page:String(page)}));
  async function upload(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');try{const item=await api<IntakeItem>('/api/intake/','POST',data);window.location.hash='emails/'+item.id;}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <><div className="page-heading"><h1>{EMAIL_STAGING}</h1></div><Feedback>{error}</Feedback>
    <form className="upload-form" onSubmit={upload}><label>Saved Email (.eml or .msg)<input type="file" name="file" accept=".eml,.msg" required/></label><button className="primary" disabled={busy}>{busy?'Reading…':'Review Message'}</button></form>
    <div className="filter-bar compact"><Select label="Status" value={status} onChange={v=>{setStatus(v);setPage(1);}}><option value="pending">Pending</option><option value="accepted">Accepted</option><option value="dismissed">Dismissed</option><option value="all">All</option></Select>{isAdmin&&<Select label="Scope" value={scope} onChange={v=>{setScope(v);setPage(1);}}><option value="team">Team</option><option value="mine">Personal</option></Select>}</div>
    <ResourceState resource={resource}/><div className="table-wrap" tabIndex={0}><table><thead><tr><th>Subject</th><th>Sender (Unverified)</th><th>Message Date</th><th>Status</th>{team&&<th>Owner</th>}</tr></thead><tbody>{resource.data?.results.map(item=><tr key={item.id}><td><a href={'#emails/'+item.id}>{item.subject}</a>{item.copy_of_name&& <span className="badge">Copy</span>}</td><td>{item.sender||'—'}</td><td>{time(item.occurred_at)}</td><td className="capitalize">{item.status}</td>{team&&<td>{item.owner_name}</td>}</tr>)}</tbody></table>{resource.data?.count===0&&<div className="empty">No messages</div>}</div><Pagination page={page} next={!!resource.data?.next} previous={!!resource.data?.previous} change={setPage}/>
  </>;
}
// Pictures and documents kept from the email (signature logos and icons are left out). Pictures show as previews.
function EmailFiles({files,note}:{files:EmailFile[];note?:string}) {
  if(!files?.length)return null;
  const size=(bytes:number)=>bytes<1024*1024?Math.max(1,Math.round(bytes/1024))+' KB':(bytes/1024/1024).toFixed(1)+' MB';
  const pictures=files.filter(f=>f.content_type.startsWith('image/'));const documents=files.filter(f=>!f.content_type.startsWith('image/'));
  return <div className="email-files"><h3>Files from the Email ({files.length})</h3>{note&&<p className="muted">{note}</p>}
    {!!pictures.length&&<ul className="email-pictures">{pictures.map(f=><li key={f.id}><a href={'/api/attachments/'+f.id+'/'}><img src={'/api/attachments/'+f.id+'/'} alt={f.filename} loading="lazy"/><span>{f.filename}</span></a></li>)}</ul>}
    {!!documents.length&&<ul className="email-documents">{documents.map(f=><li key={f.id}><a href={'/api/attachments/'+f.id+'/'}>{f.filename}</a> <span className="muted">({size(f.size)})</span></li>)}</ul>}</div>;
}
// Dismissing is never final: whoever dismissed a message, or an administrator, can restore it. Only administrators can delete it for good.
function DismissedActions({item,shared,changed}:{item:IntakeItem;shared:Shared;changed:()=>void}) {
  const isAdmin=shared.user.capabilities.includes('user.manage');const canRestore=isAdmin||item.reviewed_by===shared.user.id;
  const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [deleting,setDeleting]=useState(false);
  async function restore(){setBusy(true);setError('');try{await api('/api/intake/'+item.id+'/','POST',{decision:'restore',version:item.version});changed();}catch(e){setError(message(e));}finally{setBusy(false);}}
  async function remove(){setBusy(true);setError('');try{await api('/api/intake/'+item.id+'/','DELETE');window.location.hash='emails';}catch(e){setError(message(e));setBusy(false);}}
  return <><Feedback>{error}</Feedback><div className="dismissed-bar"><p>Dismissed{item.reviewed_by_name?' by '+item.reviewed_by_name:''}{item.reviewed_at?' on '+time(item.reviewed_at):''}.</p>
    <div className="heading-actions">{canRestore&&<button className="primary" disabled={busy} onClick={()=>void restore()}>Restore to {EMAIL_STAGING}</button>}{isAdmin&&<button className="danger-button" disabled={busy} onClick={()=>setDeleting(true)}>Delete Permanently</button>}</div></div>
    <pre className="email-body">{item.body}</pre><EmailFiles files={item.files}/>
    {deleting&&<Modal title="Delete This Email Permanently?" close={()=>setDeleting(false)}><div className="stack"><p><strong>{item.subject}</strong></p><p>It is removed from {EMAIL_STAGING} for everyone and cannot be restored. Nothing else in the CRM changes.</p>
      <div className="form-actions"><button type="button" onClick={()=>setDeleting(false)} disabled={busy}>Cancel</button><button type="button" className="danger-primary" disabled={busy} onClick={()=>void remove()}>{busy?'Deleting…':'Delete Permanently'}</button></div></div></Modal>}</>;
}
export function EmailStagingReview({id,shared}:{id:string;shared:Shared}) {
  const resource=useResource<IntakeItem>('/api/intake/'+id+'/');const [organization,setOrganization]=useState('');const [withAction,setWithAction]=useState(false);const [newContact,setNewContact]=useState<{name:string;job_title:string;email:string}|null>(null);const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  const contacts=useResource<{id:string;name:string;email:string;is_active:boolean}[]>(organization?'/api/organizations/'+organization+'/contact-options/':null);
  // Someone on the email who is already a contact here is chosen for you; people not yet in the CRM can be added in one click.
  const people=resource.data?.people||[];const addresses=new Set(people.map(p=>p.email));
  const onEmail=contacts.data?.find(c=>c.is_active&&c.email&&addresses.has(c.email.toLowerCase()))?.id||'';
  const newPeople=people.filter(p=>!p.known).slice(0,3);
  useEffect(()=>{if(resource.data){setOrganization(resource.data.suggested_organizations?.length===1?resource.data.suggested_organizations[0].id:'');setWithAction(!!resource.data.suggested_action);}},[resource.data]);
  async function review(decision:'accept'|'dismiss',form?:HTMLFormElement){if(!resource.data)return;setBusy(true);setError('');const data=form?new FormData(form):null;
    try{await api('/api/intake/'+id+'/','POST',{decision,version:resource.data.version,...(decision==='accept'&&data?{organization,contact:newContact?null:data.get('contact')||null,...(newContact?{new_contact:newContact}:{}),activity_type:data.get('activity_type'),milestone:data.get('milestone')||'',notes:data.get('notes'),notify_users:data.getAll('notify_users').map(Number),...(withAction?{next_action:{title:data.get('action_title'),contact:data.get('contact')||null,assigned_to:Number(data.get('assigned_to')),due_date:data.get('due_date')}}:{})}:{})});resource.reload();}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <><a className="back-link" href="#emails">← {EMAIL_STAGING}</a><ResourceState resource={resource}/>{resource.data&&<><div className="page-heading"><h1>{resource.data.subject}</h1></div><p className="page-note">Sender: {resource.data.sender||'Unknown'} · {time(resource.data.occurred_at)}</p>{resource.data.copy_of_name&&resource.data.status==='pending'&&<p className="feedback info" role="status"><strong>Copy:</strong> {resource.data.copy_of_name} already forwarded this email{resource.data.copy_of_status==='accepted'?' and it is logged':''}. Dismiss this copy unless you need to log it separately.</p>}<Feedback>{error}</Feedback>
    {resource.data.status==='dismissed'?<DismissedActions item={resource.data} shared={shared} changed={resource.reload}/>:resource.data.status!=='pending'?<><Feedback success>Message {resource.data.status}.</Feedback>{resource.data.organization&&<a href={"#organization/"+resource.data.organization}>View Organization</a>}<pre className="email-body">{resource.data.body}</pre><EmailFiles files={resource.data.files}/></>:
    <div className="intake-review"><section><h2>Message</h2><pre className="email-body">{resource.data.body}</pre><EmailFiles files={resource.data.files} note="Added to the activity when you accept the email."/></section><form className="stack" onSubmit={e=>{e.preventDefault();void review('accept',e.currentTarget);}}><h2>CRM Entry</h2><OrganizationPicker value={organization} onChange={setOrganization} shared={shared}/>{resource.data.suggested_organizations?.length===1&&<p className="muted">Suggested from the people on this email</p>}
      <Select label="Channel" name="activity_type" defaultValue="email">{CORRESPONDENCE_TYPES.map(([key,name])=><option key={key} value={key}>{name}</option>)}</Select>
      {newContact?<div className="inline-create"><div className="form-grid"><label>New Contact Name<input value={newContact.name} maxLength={200} required onChange={e=>setNewContact({...newContact,name:e.target.value})}/></label><label>Job Title<input value={newContact.job_title} maxLength={200} onChange={e=>setNewContact({...newContact,job_title:e.target.value})}/></label></div><label>Email<input type="email" value={newContact.email} maxLength={254} onChange={e=>setNewContact({...newContact,email:e.target.value})}/></label><button type="button" className="link-button" onClick={()=>setNewContact(null)}>Remove</button></div>
        :<><Select label="Contact (Optional)" name="contact" key={organization+(contacts.data?':loaded':'')} defaultValue={onEmail}><option value="">No Contact</option>{contacts.data?.filter(c=>c.is_active).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</Select>
          {organization&&<>{newPeople.map(p=><button key={p.email} type="button" className="table-button" onClick={()=>setNewContact({name:guessName(p),job_title:'',email:p.email})}>+ Add {p.name?guessName(p)+' ('+p.email+')':p.email}</button>)}<button type="button" className="table-button" onClick={()=>setNewContact({name:'',job_title:'',email:''})}>{newPeople.length?'+ Add Someone Else':'+ Add Contact'}</button></>}</>}
      <MilestoneField/>
      <label>Summary / Outcome<textarea name="notes" rows={6} defaultValue={resource.data.body} maxLength={10000} required/></label>
      <p className="muted">Owner in the Activity Log: {resource.data.owner_name} (forwarded or uploaded this email)</p>
      <label className="check-label"><input type="checkbox" checked={withAction} onChange={e=>setWithAction(e.target.checked)}/>Add a Next Step</label>
      {withAction&&<><label>Next Step<input name="action_title" defaultValue={resource.data.suggested_action?.title||''} required maxLength={240}/></label><div className="form-grid"><Select label="Assigned to" name="assigned_to" defaultValue={shared.user.id}>{shared.owners.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</Select><label>Due Date<input type="date" name="due_date" defaultValue={resource.data.suggested_action?.due_date||''} required/></label></div></>}
      <fieldset className="choice-list"><legend>Email Summary to (Optional)</legend>{shared.owners.map(u=><label className="check-label" key={u.id}><input type="checkbox" name="notify_users" value={u.id} disabled={!u.can_receive_email}/>{u.name}{!u.can_receive_email?' (No Email Configured)':''}</label>)}</fieldset>
      <div className="form-actions"><button type="button" disabled={busy} onClick={()=>void review('dismiss')}>Dismiss</button><button className="primary" disabled={busy||!organization}>{busy?'Saving…':'Accept into CRM'}</button></div>
    </form></div>}
  </>}</>;
}
