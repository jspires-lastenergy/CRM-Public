import {useState} from 'react';
import type {Contact,Shared} from './types';
import {ContactForm} from './forms';
import {Feedback,LoadMore,RecordPanel,ResourceState,useResource,useScrollingList} from './ui';
import {DeleteButton} from './deletion';
import {titleCase} from './copy';
import {date} from './ui';
import {Select,Suggest} from './controls';

function Verification({value,basis='',confidence='unknown'}:{value:string;basis?:string;confidence?:string}) {
  const label=value==='unknown'||!value?'Unverified':titleCase(value);
  return <span className={'verification-badge '+(value||'unknown')} title={[basis,confidence!=='unknown'?'Confidence: '+confidence:''].filter(Boolean).join(' · ')||'Verification Not Recorded'}><span aria-hidden="true" className="verification-dot"/>{label}</span>;
}

function ContactPreview({id,shared,close,edit,deleted}:{id:string;shared:Shared;close:()=>void;edit:(contact:Contact)=>void;deleted:()=>void}) {
  const resource=useResource<Contact>('/api/contacts/'+id+'/');const contact=resource.data;
  const source=Object.entries(contact?.legacy_fields||{}).filter(([,value])=>value.trim()&&value.trim()!=='—');
  return <RecordPanel title={contact?.name||'Contact Details'} eyebrow="Contact Details" close={close} actions={contact&&<>{contact.email&&<a className="button-link" href={'mailto:'+contact.email}>Email</a>}{contact.phone&&<a className="button-link" href={'tel:'+contact.phone}>Call</a>}{shared.canWrite&&<button className="primary" onClick={()=>edit(contact)}>Edit Contact</button>}<DeleteButton kind="contact" id={contact.id} createdBy={contact.created_by} shared={shared} onDeleted={deleted}/></>}>
    <ResourceState resource={resource}/>{contact&&<>
      <div className="contact-panel-identity">{contact.job_title&&<p>{contact.job_title}</p>}<a href={'#organization/'+contact.organization}>{contact.organization_name}</a>{!contact.is_active&&<span className="record-inactive">Inactive Contact</span>}</div>
      <section className="contact-panel-section"><h3>Contact Information</h3><dl className="contact-properties">
        <div><dt>Email</dt><dd>{contact.email?<><a href={'mailto:'+contact.email}>{contact.email}</a><Verification value={contact.email_verification} basis={contact.email_basis} confidence={contact.email_confidence}/></>:<span className="muted">—</span>}</dd></div>
        <div><dt>Phone</dt><dd>{contact.phone?<><a href={'tel:'+contact.phone}>{contact.phone}</a><Verification value={contact.phone_verification} basis={contact.phone_basis} confidence={contact.phone_confidence}/></>:<span className="muted">—</span>}</dd></div>
        <div><dt>Location</dt><dd>{contact.location||<span className="muted">—</span>}</dd></div>
      </dl></section>
      <section className="contact-panel-section"><h3>Notes</h3>{contact.notes?<p className="contact-full-notes">{contact.notes}</p>:<p className="muted">—</p>}</section>
      <details className="contact-panel-section contact-source"><summary>Source and Verification</summary><dl className="contact-properties source-properties">{[['Email Basis',contact.email_basis],['Email Confidence',contact.email_confidence==='unknown'?'':titleCase(contact.email_confidence)],['Phone Basis',contact.phone_basis],['Phone Confidence',contact.phone_confidence==='unknown'?'':titleCase(contact.phone_confidence)]].filter(([,value])=>value).map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>{!contact.email_basis&&!contact.phone_basis&&contact.email_confidence==='unknown'&&contact.phone_confidence==='unknown'&&<p className="muted">—</p>}</details>
      {source.length>0&&<details className="contact-panel-section contact-source"><summary>Imported Fields <span>{source.length}</span></summary><dl className="contact-properties source-properties">{source.map(([key,value])=><div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl></details>}
    </>}
  </RecordPanel>;
}

const Cell=({value}:{value?:string})=><td>{value?<span className="contact-single-line" title={value}>{value}</span>:<span className="empty-cell">—</span>}</td>;

export function Contacts({shared,organization,query:route=''}:{shared:Shared;organization?:string;query?:string}) {
  const [orgFilter,setOrgFilter]=useState('');const [location,setLocation]=useState('');const [query,setQuery]=useState(()=>new URLSearchParams(route).get('q')||'');
  const [editing,setEditing]=useState<Contact|true|null>(null);const [preview,setPreview]=useState<string|null>(new URLSearchParams(route).get('contact'));const [notice,setNotice]=useState('');
  const options=useResource<{organizations:{id:string;name:string}[];locations:string[]}>(organization?null:'/api/options/');
  const url='/api/contacts/?'+new URLSearchParams({q:query,location,...((organization||orgFilter)?{organization:organization||orgFilter}:{})});
  const resource=useScrollingList<Contact>(url);
  return <section className={'contacts-workspace'+(organization?' detail-section':'')}><div className={organization?'section-heading':'page-heading'}>{organization?<h2>Contacts</h2>:<h1>Contacts</h1>}{shared.canWrite&&<button className={organization?'':'primary'} onClick={()=>setEditing(true)}>+ New Contact</button>}</div>
    <Feedback success>{notice}</Feedback>{!organization&&<div className="contacts-toolbar"><label className="contact-search"><span className="sr-only">Search Contacts</span><input type="search" value={query} onChange={event=>{setQuery(event.target.value);}} placeholder="Search contacts or organizations"/></label><Select label="Organization" value={orgFilter} onChange={v=>{setOrgFilter(v);}}><option value="">All Organizations</option>{options.data?.organizations.map(org=><option key={org.id} value={org.id}>{org.name}</option>)}</Select><label>Location<Suggest items={options.data?.locations||[]} value={location} onChange={setLocation} placeholder="All locations"/></label><span className="contact-count">{resource.count?.toLocaleString()??'—'} {resource.count===1?'Contact':'Contacts'}</span></div>}
    <ResourceState resource={resource}/><div className="table-wrap contacts-table-wrap scrolling-table" tabIndex={0} aria-busy={resource.loading}><table className="crm-data-table contacts-table"><caption className="sr-only">Contacts — Select a Name to View Full Details</caption><colgroup>{!organization&&<><col className="contact-id-column"/><col className="contact-org-column"/></>}<col className="contact-rank-column"/><col className="contact-owner-column"/><col className="contact-name-column"/><col className="contact-title-column"/><col className="contact-function-column"/><col className="contact-location-column"/><col className="contact-email-column"/><col className="contact-basis-column"/><col className="contact-confidence-column"/><col className="contact-touched-column"/><col className="contact-notes-column"/><col className="contact-phone-column"/><col className="contact-actions-column"/></colgroup><thead><tr>{!organization&&<><th scope="col">Account ID</th><th scope="col">Counterparty</th></>}<th scope="col">Acct Rank</th><th scope="col">Owner</th><th scope="col">Name</th><th scope="col">Title</th><th scope="col">Function</th><th scope="col">Location</th><th scope="col">Email</th><th scope="col">Email Basis</th><th scope="col">Confidence</th><th scope="col">Last Touched</th><th scope="col">Notes</th><th scope="col">Phone</th><th scope="col"><span className="sr-only">Details</span></th></tr></thead><tbody>{resource.items.map(contact=><tr key={contact.id} className={preview===contact.id?'is-previewed':''} onClick={event=>{if(!(event.target as HTMLElement).closest('a,button'))setPreview(contact.id);}}>
      {!organization&&<><td className="date-cell">{contact.organization_tracker_id}</td><td><a className="contact-single-line" href={'#organization/'+contact.organization} title={contact.organization_name}>{contact.organization_name}</a></td></>}
      <Cell value={contact.legacy_fields['Acct Rank']}/><Cell value={contact.owner_name}/>
      <td><button className="contact-name-button" onClick={()=>setPreview(contact.id)} title={contact.name}>{contact.name}</button>{!contact.is_active&&<span className="contact-secondary">Inactive</span>}</td>
      <Cell value={contact.job_title}/><Cell value={contact.legacy_fields['Function']}/>
      <Cell value={contact.location}/>
      <td>{contact.email?<a className="contact-single-line" href={'mailto:'+contact.email} title={contact.email}>{contact.email}</a>:<span className="empty-cell">—</span>}</td>
      <Cell value={contact.email_basis}/><Cell value={contact.email_confidence==='unknown'?'':titleCase(contact.email_confidence)}/>
      <td className="date-cell">{contact.last_touched?date(contact.last_touched):'—'}</td>
      <td>{contact.notes?<button className="contact-note-button" onClick={()=>setPreview(contact.id)} ><span className="sr-only">Notes for {contact.name}: </span>{contact.notes.replace(/\s+/g,' ').trim()}</button>:Object.values(contact.legacy_fields).some(value=>value.trim())?<button className="contact-note-button source-only" onClick={()=>setPreview(contact.id)} ><span>View Details</span><span className="sr-only"> for {contact.name}</span></button>:<span className="empty-cell">—</span>}</td>
      <td>{contact.phone?<a className="contact-single-line" href={'tel:'+contact.phone} title={contact.phone}>{contact.phone}</a>:<span className="empty-cell">—</span>}</td>
      <td><button className="contact-preview-button" onClick={()=>setPreview(contact.id)} aria-label={'View Details for '+contact.name}><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true"><path d="m9 5 7 7-7 7"/></svg></button></td>
    </tr>)}</tbody></table>{resource.count===0&&<div className="empty">{organization&&!query?'No contacts yet':'No contacts match'}</div>}<LoadMore list={resource} label="Contacts"/></div>
    {preview&&!editing&&<ContactPreview id={preview} shared={shared} close={()=>setPreview(null)} edit={setEditing} deleted={()=>{setPreview(null);resource.reload();setNotice('Contact deleted.');}}/>}
    {editing&&<ContactForm contact={editing===true?undefined:editing} organization={organization} shared={shared} close={()=>setEditing(null)} saved={()=>{setEditing(null);setNotice('Contact saved.');resource.reload();}}/>}
  </section>;
}
