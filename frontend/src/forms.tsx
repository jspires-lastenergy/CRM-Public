import { useState, useRef, useEffect, type FormEvent } from 'react';
import { api, type Organization, type Activity, type Page } from './api';
import type {Contact,NextAction,Shared,Options} from './types';
import {titleCase,typeName,CORRESPONDENCE_TYPES,MILESTONES} from './copy';
import type {GmailStatus} from './gmail';
import {Feedback,Modal,localNow,message,useResource} from './ui';
import {Lookup,type Option} from './lookup';
import {Select,Suggest} from './controls';

type Props={shared:Shared;close:()=>void;saved:()=>void};
// Workbook columns with no CRM field of their own are kept in the record's source details.
const ORG_SOURCE_FIELDS=['Status','Company Context','Email Format (confidence)'];
// Owner is not edited here: like the workbook, it follows the account's Lead.
const CONTACT_SOURCE_FIELDS=['Function','Acct Rank'];
function workbookFields(current:Record<string,string>|undefined,data:FormData,names:string[]){const next={...(current||{})};for(const name of names){const value=String(data.get('source:'+name)||'').trim();if(value)next[name]=value;else delete next[name];}return next;}

export function OrganizationForm({organization:o,shared,close,saved}:{organization?:Organization;shared:Shared;close:()=>void;saved:(o:Organization)=>void}) {
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);const options=useResource<Options>('/api/options/');
  async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');
    const text=['name','website','record_type','stage','segment','market','tier','instrument','project_site','next_step','notes'];
    const body:Record<string,unknown>=Object.fromEntries(text.map(key=>[key,String(data.get(key)||'')]));
    Object.assign(body,{locations:String(data.get('locations')||'').split('\n').map(v=>v.trim()).filter(Boolean),lead:data.get('lead')?Number(data.get('lead')):null,support:data.getAll('support').map(Number),follow_up_date:data.get('follow_up_date')||null,legacy_fields:workbookFields(o?.legacy_fields,data,ORG_SOURCE_FIELDS),...(o?{version:o.version}:{})});
    try{saved(await api<Organization>(o?'/api/organizations/'+o.id+'/':'/api/organizations/',o?'PATCH':'POST',body));}catch(e){setError(message(e));}finally{setBusy(false);}}
  const firstStage=(shared.stages.find(s=>s.key==='outreach')||shared.stages[0])?.key;
  return <Modal title={o?'Edit Organization':'New Organization'} close={close}><form onSubmit={submit} className="stack"><Feedback>{error}</Feedback>
    {/* Fields follow the Deal Tracker's column order. */}
    <label>Counterparty<input name="name" defaultValue={o?.name} maxLength={200} required/></label>
    <div className="form-grid"><label>Record Type<Suggest name="record_type" items={options.data?.record_types||[]} defaultValue={o?.record_type} maxLength={100}/></label><label>Segment<Suggest name="segment" items={options.data?.segments||[]} defaultValue={o?.segment} maxLength={200}/></label></div>
    {/* Suggestions come from the workbook's Lists sheet; other values are still accepted. */}
    <div className="form-grid"><label>Market<input name="market" defaultValue={o?.market} maxLength={200}/></label><label>Tier<Suggest name="tier" items={options.data?.workbook_lists['Tier']||[]} defaultValue={o?.tier} maxLength={60}/></label></div>
    <div className="form-grid"><label>Status<Suggest name="source:Status" items={options.data?.workbook_lists['Status']||[]} defaultValue={o?.legacy_fields?.['Status']} maxLength={200} placeholder="e.g. Target"/></label><label>Instrument<input name="instrument" defaultValue={o?.instrument} maxLength={100}/></label></div>
    <label>Project / Site<textarea name="project_site" rows={2} defaultValue={o?.project_site} maxLength={4000}/></label>
    <div className="form-grid"><Select label="Lead" name="lead" key={shared.owners.length} defaultValue={o?(o.lead||''):shared.user.id}><option value="">{o?.legacy_lead&&!o.lead?'Unassigned (Workbook: '+o.legacy_lead+')':'Unassigned'}</option>{o?.lead&&!shared.owners.some(u=>u.id===o.lead)&&<option value={o.lead}>{o.lead_name} (Inactive)</option>}{shared.owners.map(u=><option key={u.id} value={u.id}>{u.name}</option>)}</Select><Select label="Stage" name="stage" key={shared.stages.length} defaultValue={o?.stage||firstStage}>{shared.stages.map(s=><option key={s.key} value={s.key}>{s.name}</option>)}</Select></div>
    <details className="inline-help"><summary>Support{o?.support_names.length?' ('+o.support_names.length+')':o?.legacy_support?' (Workbook: '+o.legacy_support+')':''}</summary><fieldset className="choice-list"><legend>Support</legend>{shared.owners.map(u=><label className="check-label" key={u.id}><input type="checkbox" name="support" value={u.id} defaultChecked={o?.support.includes(u.id)}/>{u.name}</label>)}</fieldset></details>
    <label>Next Step<textarea name="next_step" rows={2} maxLength={5000} defaultValue={o?.next_step}/></label>
    <label>Reply Due<input name="follow_up_date" type="date" defaultValue={o?.follow_up_date||''}/></label>
    <label>Notes & Key Blocker<textarea name="notes" rows={3} maxLength={10000} defaultValue={o?.notes}/></label>
    <label>Company Context<textarea name="source:Company Context" rows={2} maxLength={10000} defaultValue={o?.legacy_fields?.['Company Context']}/></label>
    <label>Email Format (confidence)<input name="source:Email Format (confidence)" defaultValue={o?.legacy_fields?.['Email Format (confidence)']} maxLength={300} placeholder="e.g. first.last@company.com (High)"/></label>
    <details className="inline-help"><summary>More Details</summary><div className="stack">
      <label>Website<input name="website" inputMode="url" autoComplete="off" spellCheck={false} placeholder="e.g. company.com" defaultValue={o?.website} maxLength={500}/></label>
      <label>Locations (One per Line)<textarea name="locations" rows={2} defaultValue={o?.locations.join('\n')}/></label>
    </div></details>
    {/* Saving waits for the stage and people lists, so the defaults above are always filled in. */}
    <Actions close={close} busy={busy} disabled={!shared.stages.length||!shared.owners.length} label="Save Organization"/></form></Modal>;
}
// With shared (and edit rights), a name with no match can be created on the spot, with the current user as Lead; details are added later.
export function OrganizationPicker({value,onChange,disabled=false,shared}:{value:string;onChange:(id:string)=>void;disabled?:boolean;shared?:Shared}) {
  const [selected,setSelected]=useState<Option|null>(null);
  useEffect(()=>{if(!value){setSelected(null);return;}if(selected?.id===value)return;let current=true;
    api<Organization>('/api/organizations/'+value+'/').then(o=>{if(current)setSelected({id:o.id,name:o.name});}).catch(()=>{if(current)setSelected({id:value,name:'Selected Organization'});});
    return()=>{current=false;};},[value]);
  const load=(q:string)=>api<Page<Organization>>('/api/organizations/?q='+encodeURIComponent(q)).then(page=>page.results.slice(0,8).map(o=>({id:o.id,name:o.name,detail:[o.record_type,o.stage_name].filter(Boolean).join(' · ')})));
  const create=async(name:string):Promise<Option>=>{const o=await api<Organization>('/api/organizations/','POST',{name:name.trim(),lead:shared!.user.id});return {id:o.id,name:o.name,detail:'New Organization'};};
  return <Lookup label="Organization" placeholder="Search or add an organization" selected={selected} disabled={disabled} onSelect={o=>{setSelected(o);onChange(o?.id||'');}} load={load} create={shared?.canWrite?{label:q=>'+ Create Organization “'+q.trim()+'”',run:create}:undefined}/>;
}
export function ContactForm({contact,organization,shared,close,saved}:Props&{contact?:Contact;organization?:string}) {
  const [provenance,setProvenance]=useState<Record<string,string>>(Object.fromEntries(['email','phone'].flatMap(kind=>['basis','verification','confidence'].map(field=>[kind+'_'+field,String(contact?.[(kind+'_'+field) as keyof Contact]||(field==='basis'?'':'unknown'))]))));
  const [org,setOrg]=useState(contact?.organization||organization||'');const [error,setError]=useState('');const [busy,setBusy]=useState(false);const options=useResource<Options>('/api/options/');
  async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');
    try{await api(contact?'/api/contacts/'+contact.id+'/':'/api/contacts/',contact?'PATCH':'POST',{organization:org,name:data.get('name'),job_title:data.get('job_title'),email:data.get('email'),phone:data.get('phone'),...provenance,location:data.get('location'),notes:data.get('notes'),legacy_fields:workbookFields(contact?.legacy_fields,data,CONTACT_SOURCE_FIELDS),is_active:contact?data.get('is_active')==='on':true,...(contact?{version:contact.version}:{})});saved();}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <Modal title={contact?'Edit Contact':'New Contact'} close={close}><form className="stack" onSubmit={submit}><Feedback>{error}</Feedback>
    {!organization&&(contact?<label>Organization<input value={contact.organization_name} readOnly/></label>:<OrganizationPicker value={org} onChange={setOrg} shared={shared}/>)}
    <label>Name<input name="name" defaultValue={contact?.name} maxLength={200} required/></label><div className="form-grid"><label>Title<input name="job_title" defaultValue={contact?.job_title} maxLength={200}/></label><label>Function<Suggest name="source:Function" items={options.data?.workbook_lists['Function']||[]} defaultValue={contact?.legacy_fields?.['Function']} maxLength={200}/></label></div>
    {['email','phone'].map(kind=><div key={kind}><label>{kind==='email'?'Email':'Phone'}<input type={kind==='email'?'email':'tel'} name={kind} defaultValue={kind==='email'?contact?.email:contact?.phone} maxLength={kind==='email'?254:60} onChange={()=>setProvenance(v=>({...v,[kind+'_verification']:'unknown',[kind+'_confidence']:'unknown',[kind+'_basis']:''}))}/></label><details className="inline-help"><summary>{kind==='email'?'Email':'Phone'} Source and Verification</summary><div className="form-grid"><Select label="Verification" aria-label={kind+' Verification'} value={provenance[kind+'_verification']} onChange={v=>setProvenance({...provenance,[kind+'_verification']:v})}>{['unknown','assumed','scraped','verified'].map(v=><option key={v} value={v}>{titleCase(v)}</option>)}</Select><Select label="Confidence" value={provenance[kind+'_confidence']} onChange={v=>setProvenance({...provenance,[kind+'_confidence']:v})}>{['unknown','low','medium','high'].map(v=><option key={v} value={v}>{titleCase(v)}</option>)}</Select></div><label>Source / Basis<input maxLength={100} value={provenance[kind+'_basis']} onChange={e=>setProvenance({...provenance,[kind+'_basis']:e.target.value})} placeholder="e.g. company website"/></label></details></div>)}
    <label>Location<input name="location" defaultValue={contact?.location} maxLength={300}/></label><label>Acct Rank<input name="source:Acct Rank" defaultValue={contact?.legacy_fields?.['Acct Rank']} maxLength={60}/></label><label>Notes<textarea name="notes" defaultValue={contact?.notes} rows={4} maxLength={10000}/></label>
    {contact&&<label className="check-label"><input type="checkbox" name="is_active" defaultChecked={contact.is_active}/>Active Contact</label>}
    <Actions close={close} busy={busy} label="Save Contact" disabled={!org}/></form></Modal>;
}
export function NextStepForm({action,shared,close,saved}:{action:NextAction;shared:Shared;close:()=>void;saved:()=>void}) {
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');
    try{await api('/api/actions/'+action.id+'/','PATCH',{title:data.get('title'),assigned_to:Number(data.get('assigned_to')),due_date:data.get('due_date'),status:data.get('status'),version:action.version});saved();}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <Modal title="Edit Next Step" close={close}><form className="stack" onSubmit={submit}><Feedback>{error}</Feedback>
    <label>Next Step<input name="title" defaultValue={action.title} maxLength={240} required/></label>
    <div className="form-grid"><Select label="Assigned to" name="assigned_to" defaultValue={action.assigned_to} required>{!shared.owners.some(o=>o.id===action.assigned_to)&&<option value={action.assigned_to}>{action.assigned_to_name} (Inactive — Select a Replacement)</option>}{shared.owners.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</Select><label>Due Date<input type="date" name="due_date" defaultValue={action.due_date} required/></label></div>
    <Select label="Status" name="status" defaultValue={action.status}><option value="open">Open</option><option value="completed">Completed</option><option value="cancelled">Cancelled</option></Select>
    <Actions close={close} busy={busy} label="Save Next Step" disabled={!shared.owners.length}/></form></Modal>;
}
type NewContact={name:string;job_title:string;email:string};
const NEEDS_ATTENDEE=['call','meeting','site_visit','conference'];
// Logs one reach-out or reply against an organization, optionally moving its stage.
// Organizations are created with their own form, not here.
export function CorrespondenceForm({organization='',shared,close,saved}:{organization?:string;shared:Shared;close:()=>void;saved:(activity:Activity)=>void}) {
  const [org,setOrg]=useState(organization);
  const current=useResource<Organization>(org?'/api/organizations/'+org+'/':null);const [stage,setStage]=useState('');
  const contacts=useResource<Contact[]>(org?'/api/organizations/'+org+'/contact-options/':null);
  // Fill in the current stage once loaded, without overwriting a choice the user already made.
  useEffect(()=>{setStage(value=>value||current.data?.stage||'');},[current.data?.stage]);
  const [emailQuery,setEmailQuery]=useState('');const [emailPage,setEmailPage]=useState(1);const [emails,setEmails]=useState<string[]>([]);
  const staged=useResource<Page<{id:string;subject:string;sender:string;body:string;occurred_at:string}>>('/api/intake/?'+new URLSearchParams({available:'true',status:'pending',q:emailQuery,page:String(emailPage)}));
  useEffect(()=>{const update=()=>staged.reload();window.addEventListener('focus',update);return()=>window.removeEventListener('focus',update);},[staged.reload]);
  const [parent,setParent]=useState<Option|null>(null);
  const [requestId]=useState(()=>crypto.randomUUID());const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  const [participants,setParticipants]=useState<string[]>([]);const [newContacts,setNewContacts]=useState<NewContact[]>([]);const [attendees,setAttendees]=useState<number[]>([shared.user.id]);
  const mail=useResource<GmailStatus>('/api/gmail/');
  const [emailSummary,setEmailSummary]=useState(false);
  const [excluded,setExcluded]=useState<number[]>([]);const [extraUsers,setExtraUsers]=useState<number[]>([]);
  const notify=shared.owners.filter(u=>u.can_receive_email&&((attendees.includes(u.id)&&!excluded.includes(u.id))||extraUsers.includes(u.id))).map(u=>u.id);
  const [externalEmails,setExternalEmails]=useState<string[]>([]);const [otherEmails,setOtherEmails]=useState('');
  const canEmail=!!mail.data?.sending_enabled&&(mail.data.transport!=='gmail'||mail.data.connected);
  const [steps,setSteps]=useState<{title:string;assigned_to:number;due_date:string}[]>([]);
  const [files,setFiles]=useState<File[]>([]);const uploaded=useRef(new Map<File,string>());const [kind,setKind]=useState('call');
  function chooseOrganization(id:string){setOrg(id);setStage('');setParticipants([]);setNewContacts([]);setParent(null);setExternalEmails([]);}
  const updateContact=(index:number,field:keyof NewContact,value:string)=>setNewContacts(rows=>rows.map((c,i)=>i===index?{...c,[field]:value}:c));
  async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');
    try{
      if(!org)throw new Error('Choose an organization.');
      if(NEEDS_ATTENDEE.includes(kind)&&!participants.length&&!newContacts.length)throw new Error('Choose or add at least one external attendee.');
      if(files.length>5||files.some(f=>f.size>5*1024*1024))throw new Error('Choose at most five attachments, up to 5 MB each.');
      for(const file of files){if(!uploaded.current.has(file)){const upload=new FormData();upload.append('file',file);const result=await api<{id:string}>('/api/attachments/','POST',upload);uploaded.current.set(file,result.id);}}
      const stageChange=stage&&current.data&&stage!==current.data.stage?{organization_stage:stage}:{};
      saved(await api<Activity>('/api/organizations/'+org+'/activities/','POST',{...stageChange,...(newContacts.length?{new_contacts:newContacts}:{}),milestone:data.get('milestone'),activity_type:kind,occurred_at:new Date(String(data.get('occurred_at'))).toISOString(),notes:data.get('notes'),next_steps:steps.map(s=>s.title).join('\n'),...(steps.length?{follow_ups:steps}:{}),direction:data.get('direction'),participants,related_activity:parent?.id||null,email_ids:emails,internal_attendees:attendees,email_summary:emailSummary,notify_users:emailSummary?notify:[],notify_emails:emailSummary?[...externalEmails,...otherEmails.split(/[,;\n]+/).map(v=>v.trim()).filter(Boolean)]:[],attachment_ids:files.map(f=>uploaded.current.get(f)),request_id:requestId}));
    }catch(e){setError(message(e));}finally{setBusy(false);}}
  const toggle=(values:string[],value:string)=>values.includes(value)?values.filter(v=>v!==value):[...values,value];
  const loadEarlier=(q:string)=>api<Page<Activity>>('/api/organizations/'+org+'/activities/?q='+encodeURIComponent(q)).then(page=>page.results.slice(0,8).map(a=>({id:a.id,name:typeName(a.activity_type)+' · '+new Date(a.occurred_at).toLocaleDateString(),detail:a.notes.slice(0,90)})));
  return <Modal title="Log Activity" close={close}><form onSubmit={submit} className="stack"><Feedback>{error}</Feedback>
    {!organization&&<OrganizationPicker value={org} onChange={chooseOrganization} shared={shared}/>}
    {org&&<>
      <div className="form-grid"><Select label="Channel" name="activity_type" value={kind} onChange={v=>setKind(v)}>{CORRESPONDENCE_TYPES.map(([key,name])=><option key={key} value={key}>{name}</option>)}</Select><label>Date and Time<input type="datetime-local" name="occurred_at" defaultValue={localNow()} required/></label></div>
      <MilestoneField/>
      <Select label="Stage" value={stage} onChange={v=>setStage(v)} disabled={!current.data}>{shared.stages.map(s=><option key={s.key} value={s.key}>{s.name}</option>)}</Select><Feedback>{current.error}</Feedback>
      <fieldset className="choice-list"><legend>External Attendees</legend><Feedback>{contacts.error}</Feedback>{contacts.data?.filter(c=>c.is_active).map(c=><label className="check-label" key={c.id}><input type="checkbox" checked={participants.includes(c.id)} onChange={()=>setParticipants(toggle(participants,c.id))}/>{c.name}</label>)}
        {newContacts.map((contact,index)=><div className="inline-create" key={index}><div className="form-grid"><label>New Contact Name<input value={contact.name} maxLength={200} required onChange={e=>updateContact(index,'name',e.target.value)}/></label><label>Job Title<input value={contact.job_title} maxLength={200} onChange={e=>updateContact(index,'job_title',e.target.value)}/></label></div><label>Email<input type="email" value={contact.email} maxLength={254} onChange={e=>updateContact(index,'email',e.target.value)}/></label><button type="button" className="link-button" onClick={()=>setNewContacts(rows=>rows.filter((_,i)=>i!==index))}>Remove</button></div>)}
        <button type="button" className="table-button" disabled={newContacts.length>=10} onClick={()=>setNewContacts(rows=>[...rows,{name:'',job_title:'',email:''}])}>+ Add Contact</button></fieldset>
    <fieldset className="choice-list"><legend>Internal Attendees</legend>{shared.owners.map(u=><label className="check-label" key={u.id}><input type="checkbox" checked={attendees.includes(u.id)} onChange={()=>{const add=!attendees.includes(u.id);setAttendees(v=>add?[...v,u.id]:v.filter(id=>id!==u.id));}}/>{u.name}</label>)}</fieldset>
    <label>Summary / Outcome<textarea name="notes" rows={5} maxLength={10000} required/></label><fieldset className="follow-up-editor"><legend>Next Steps (Optional)</legend>{steps.map((step,index)=><div className="todo-editor-row" key={index}><label>Next Step {index+1}<input value={step.title} maxLength={240} required onChange={e=>setSteps(rows=>rows.map((s,i)=>i===index?{...s,title:e.target.value}:s))}/></label><div className="form-grid"><Select label="Assigned to" aria-label={'Next Step '+(index+1)+' Assignee'} value={step.assigned_to} onChange={v=>setSteps(rows=>rows.map((s,i)=>i===index?{...s,assigned_to:Number(v)}:s))}>{shared.owners.map(u=><option key={u.id} value={u.id}>{u.name}</option>)}</Select><label>Complete by<input aria-label={'Next Step '+(index+1)+' Due Date'} type="date" value={step.due_date} required onChange={e=>setSteps(rows=>rows.map((s,i)=>i===index?{...s,due_date:e.target.value}:s))}/></label></div><button type="button" onClick={()=>setSteps(rows=>rows.filter((_,i)=>i!==index))}>Remove Step {index+1}</button></div>)}<button type="button" disabled={steps.length>=20} onClick={()=>setSteps(rows=>[...rows,{title:'',assigned_to:shared.user.id,due_date:''}])}>+ Add Next Step</button></fieldset>
    <details className="inline-help form-more"><summary>More Options</summary><div className="stack"><Select label="Direction" name="direction"><option value="outbound">Our Team → Counterparty</option><option value="inbound">Counterparty → Our Team</option><option value="mutual">Mutual / Ongoing Conversation</option></Select>{org&&<Lookup label="Related Earlier Activity (Optional)" placeholder="Search earlier notes" selected={parent} onSelect={setParent} load={loadEarlier}/>}<label>Attachments<input type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.txt,.csv,.docx,.xlsx" onChange={e=>setFiles(Array.from(e.target.files||[]))}/><span className="muted">Up to 5 files, 5 MB each</span></label><fieldset className="staged-email-picker"><legend>Attach Staged Emails (Optional)</legend><div className="heading-actions"><input type="search" aria-label="Find Staged Email" placeholder="Search subject or sender" value={emailQuery} onChange={e=>{setEmailQuery(e.target.value);setEmailPage(1);}}/><a href="#emails" target="_blank" rel="noreferrer">Open Email Staging to Upload an Email</a></div><Feedback>{staged.error}</Feedback>{staged.loading&&<p role="status">Loading Staged Emails…</p>}{staged.data?.results.map(email=><div className="staged-email-row" key={email.id}><label className="check-label"><input type="checkbox" checked={emails.includes(email.id)} disabled={emails.length>=10&&!emails.includes(email.id)} onChange={()=>setEmails(toggle(emails,email.id))}/>{email.subject} · {email.sender}</label><details><summary>Preview Email</summary><pre className="email-body">{email.body}</pre></details></div>)}{staged.data?.count===0&&<p className="muted">No emails match</p>}<div className="heading-actions"><button type="button" disabled={!staged.data?.previous} onClick={()=>setEmailPage(v=>v-1)}>Previous Emails</button><span>Page {emailPage} · {emails.length} Selected</span><button type="button" disabled={!staged.data?.next} onClick={()=>setEmailPage(v=>v+1)}>Next Emails</button></div></fieldset></div></details>
    {(canEmail||mail.data?.transport==='gmail'||mail.error)&&<section className="stack"><label className="check-label"><input type="checkbox" checked={emailSummary} disabled={!canEmail} onChange={e=>setEmailSummary(e.target.checked)}/>Email Summary on Submit</label>
    <Feedback>{mail.error}</Feedback>{!canEmail&&mail.data?.transport==='gmail'&&!mail.data.connected&&<p className="muted">Connect Gmail in Email Summary Settings to send summaries.</p>}
    <fieldset className="choice-list summary-recipients" disabled={!emailSummary}><legend>Summary Recipients</legend>{shared.owners.map(u=><label className="check-label" key={u.id}><input type="checkbox" disabled={!u.can_receive_email} checked={notify.includes(u.id)} onChange={()=>{if(notify.includes(u.id)){setExcluded(v=>v.includes(u.id)?v:[...v,u.id]);setExtraUsers(v=>v.filter(id=>id!==u.id));}else{setExcluded(v=>v.filter(id=>id!==u.id));setExtraUsers(v=>v.includes(u.id)?v:[...v,u.id]);}}}/>{u.name}{attendees.includes(u.id)?' (Attendee)':''}{!u.can_receive_email?' (No Email Configured)':''}</label>)}
    <details><summary>Add External or Other Recipients</summary><div className="stack">{contacts.data?.filter(c=>c.is_active&&c.email).map(c=><label className="check-label" key={c.id}><input type="checkbox" checked={externalEmails.includes(c.email)} onChange={()=>setExternalEmails(toggle(externalEmails,c.email))}/>{c.name} · {c.email}</label>)}<label>Additional Email Addresses<textarea rows={2} value={otherEmails} maxLength={13000} placeholder="Separate with commas or new lines" onChange={e=>setOtherEmails(e.target.value)}/></label></div></details>
    </fieldset></section>}
    </>}
    <Actions close={close} busy={busy} label="Save Activity"/>
  </form></Modal>;
}

function Actions({close,busy,label,disabled=false}:{close:()=>void;busy:boolean;label:string;disabled?:boolean}) {
  return <div className="form-actions"><button type="button" onClick={close} disabled={busy}>Cancel</button><button className="primary" disabled={busy||disabled}>{busy?'Saving…':label}</button></div>;
}

// Corrects an Activity Log entry: the columns people fix after logging.
// One Milestone field for Log Activity, Edit Activity and Email Staging, so it reads and behaves the same everywhere.
export function MilestoneField({defaultValue=''}:{defaultValue?:string}) {
  return <label>Milestone (Optional)<Suggest name="milestone" maxLength={100} items={MILESTONES} defaultValue={defaultValue} placeholder="Sent, Reply, Meeting…"/><span className="muted">Moves the Deal Tracker's Outreach Level and milestone columns.</span></label>;
}

export function ActivityEditForm({activity:a,close,saved}:{activity:Activity;close:()=>void;saved:()=>void}) {
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  const local=(iso:string)=>{const d=new Date(iso);return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);};
  async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');
    const body:Record<string,unknown>={activity_type:data.get('activity_type'),milestone:String(data.get('milestone')||'').trim(),notes:data.get('notes'),next_steps:data.get('next_steps')};
    // The date is sent only when changed, so a date-only imported entry keeps its date-only display.
    if(data.get('occurred_at')!==local(a.occurred_at))body.occurred_at=new Date(String(data.get('occurred_at'))).toISOString();
    try{await api('/api/activities/'+a.id+'/','PATCH',body);saved();}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <Modal title="Edit Activity" close={close}><form className="stack" onSubmit={submit}><Feedback>{error}</Feedback>
    <p className="muted">{a.organization_name}{a.organization_tracker_id?' · '+a.organization_tracker_id:''}</p>
    <div className="form-grid"><Select label="Channel" name="activity_type" defaultValue={a.activity_type}>{CORRESPONDENCE_TYPES.map(([key,name])=><option key={key} value={key}>{name}</option>)}</Select><label>Date and Time<input type="datetime-local" name="occurred_at" defaultValue={local(a.occurred_at)} max={localNow()} required/></label></div>
    <MilestoneField defaultValue={a.milestone}/>
    <label>Summary / Outcome<textarea name="notes" rows={5} maxLength={10000} defaultValue={a.notes} required/></label>
    <label>Next Step Agreed<textarea name="next_steps" rows={2} maxLength={10000} defaultValue={a.next_steps}/></label>
    <Actions close={close} busy={busy} label="Save Activity"/></form></Modal>;
}
