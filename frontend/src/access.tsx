import {useEffect,useState,type FormEvent} from 'react';
import {api,type Page,type Session} from './api';
import {Feedback,Modal,Pagination,ResourceState,date,message,time,useResource} from './ui';
import {titleCase} from './copy';
import {WorkbookNames} from './name-links';
import {Select} from './controls';

type AccessUser={id:number;name:string;username:string;email:string;role:string;approved:boolean;is_active:boolean;version:number};
type Invitation={id:string;email:string;role:string;status:string;expires_at:string;created_at:string;created_by_name:string};
const roles=['viewer','contributor','administrator'];

// Approved people who have not signed in yet are listed with the users; once they sign in, their user row replaces it.
const WAITING:Record<string,string>={pending:'Invited, Not Signed In Yet',blocked:'Invited, Approver No Longer Admin'};

export function ManageAccess({refresh}:{refresh:()=>Promise<void>}) {
  const [query,setQuery]=useState('');const [page,setPage]=useState(1);
  const users=useResource<Page<AccessUser>>('/api/admin/users/?'+new URLSearchParams({q:query,page:String(page)}));
  const invitations=useResource<Page<Invitation>>('/api/admin/invitations/?'+new URLSearchParams({waiting:'1',q:query}));
  const [editing,setEditing]=useState<AccessUser|null>(null);const [adding,setAdding]=useState(false);
  const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [notice,setNotice]=useState('');
  const siteLink=window.location.origin+'/';
  async function revoke(item:Invitation){setBusy(true);setError('');try{await api('/api/admin/invitations/'+item.id+'/revoke/','POST');invitations.reload();setNotice(item.email+' is no longer approved.');}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <><div className="page-heading"><h1>Manage Access</h1><div className="heading-actions"><a className="button-link" href="#deleted">Recently Deleted</a><button onClick={()=>{void navigator.clipboard.writeText(siteLink).then(()=>setNotice('Site link copied.')).catch(()=>setError('Copy the site link from the address bar.'));}}>Copy Site Link</button><button className="primary" onClick={()=>setAdding(true)}>+ Add User</button></div></div><Feedback>{error}</Feedback><Feedback success>{notice}</Feedback>
    <div className="list-toolbar"><label className="search-label">Find User<input type="search" value={query} onChange={e=>{setQuery(e.target.value);setPage(1);}} placeholder="Name or email"/></label><span className="muted">{users.data?.count??'—'} Users{invitations.data?.count?' · '+invitations.data.count+' Invited':''}</span></div><ResourceState resource={users}/>
    <div className="table-wrap" tabIndex={0}><table><thead><tr><th>User</th><th>Role</th><th>Access</th><th>Actions</th></tr></thead><tbody>{page===1&&invitations.data?.results.map(item=><tr key={item.id}><td><strong>{item.email}</strong><div className="muted">Invited by {item.created_by_name} on {date(item.created_at)}</div></td><td>{titleCase(item.role)}</td><td>{WAITING[item.status]||titleCase(item.status)}</td><td><button className="table-button" disabled={busy} aria-label={'Remove approval for '+item.email} onClick={()=>void revoke(item)}>Remove</button></td></tr>)}{users.data?.results.map(user=><tr key={user.id}><td><strong>{user.name}</strong><div className="muted">{user.email||'No Email Configured'}</div></td><td>{titleCase(user.role)}</td><td>{!user.is_active?'Disabled':!user.approved?'Not Approved':'Active'}</td><td><button className="table-button" aria-label={'Manage '+user.name} onClick={()=>setEditing(user)}>Manage</button></td></tr>)}</tbody></table>{users.data?.count===0&&!invitations.data?.count&&<p className="empty">No users match</p>}</div><Pagination page={page} next={!!users.data?.next} previous={!!users.data?.previous} change={setPage}/>
    <WorkbookNames/>
    {adding&&<AddUserForm close={()=>setAdding(false)} saved={(email,restored,sent)=>{setAdding(false);invitations.reload();users.reload();setNotice((restored?'Access restored for '+email+'. ':email+' is approved. ')+(sent?'A welcome email with the sign-in link is on its way.':'The welcome email could not be sent; send them the site link: '+siteLink));}}/>}
    {editing&&<AccessForm user={editing} close={()=>setEditing(null)} saved={text=>{setEditing(null);users.reload();invitations.reload();setNotice(text);void refresh();}}/>}
  </>;
}

function AddUserForm({close,saved}:{close:()=>void;saved:(email:string,restored:boolean,sent:boolean)=>void}) {
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);const [role,setRole]=useState('contributor');
  async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const email=String(new FormData(e.currentTarget).get('email')||'').trim();setBusy(true);setError('');try{const result=await api<{restored?:boolean;email_sent?:boolean}>('/api/admin/invitations/','POST',{email,role});saved(email,!!result.restored,!!result.email_sent);}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <Modal title="Add User" close={close}><form className="stack" onSubmit={submit}><Feedback>{error}</Feedback><label>Company Email<input name="email" type="email" maxLength={254} required/></label><Select label="Role" value={role} onChange={v=>setRole(v)}>{roles.map(r=><option key={r} value={r}>{titleCase(r)}</option>)}</Select>{role==='administrator'&&<label className="check-label"><input type="checkbox" required/>Allow This Person to Add Users and Manage Access</label>}<p>They get a welcome email with the sign-in link and a short overview. They sign in with this Google account.</p><div className="form-actions"><button type="button" onClick={close}>Cancel</button><button className="primary" disabled={busy}>{busy?'Adding…':'Add User'}</button></div></form></Modal>;
}

function AccessForm({user,close,saved}:{user:AccessUser;close:()=>void;saved:(notice:string)=>void}) {
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);const [role,setRole]=useState(user.role);const [removing,setRemoving]=useState(false);
  const history=useResource<Page<{actor:string;changes:string;created_at:string}>>('/api/admin/users/'+user.id+'/history/');
  async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');try{await api('/api/users/'+user.id+'/','PATCH',{role,is_active:data.get('is_active')==='on',approved:data.get('approved')==='on',version:user.version});saved('User access updated.');}catch(e){setError(message(e));}finally{setBusy(false);}}
  async function remove(){setBusy(true);setError('');try{await api('/api/users/'+user.id+'/','DELETE');saved(user.name+' was removed.');}catch(e){setError(message(e));setBusy(false);}}
  return <Modal title="Manage User" close={close}>{removing?<div className="stack"><Feedback>{error}</Feedback><p><strong>Remove {user.name}?</strong></p><p>They lose access and no longer appear in user lists. Their name stays on records they created. To bring them back, add their email again.</p><div className="form-actions"><button type="button" onClick={()=>setRemoving(false)} disabled={busy}>Cancel</button><button type="button" className="danger-primary" disabled={busy} onClick={()=>void remove()}>{busy?'Removing…':'Remove User'}</button></div></div>:<><form className="stack" onSubmit={submit}><Feedback>{error}</Feedback><strong>{user.name}</strong><span className="muted">{user.email}</span><Select label="Role" value={role} onChange={v=>setRole(v)}>{roles.map(r=><option key={r} value={r}>{titleCase(r)}</option>)}</Select>{role==='administrator'&&user.role!=='administrator'&&<label className="check-label"><input type="checkbox" required/>Allow This Person to Add Users and Manage Access</label>}<label className="check-label"><input name="is_active" type="checkbox" defaultChecked={user.is_active}/>Account Enabled</label><label className="check-label"><input name="approved" type="checkbox" defaultChecked={user.approved}/>CRM Access Approved</label><div className="form-actions"><button type="button" className="danger-button" onClick={()=>setRemoving(true)}>Remove User</button><span className="spacer"/><button type="button" onClick={close}>Cancel</button><button className="primary" disabled={busy}>{busy?'Saving…':'Save Access'}</button></div></form><details className="inline-help"><summary>Access History</summary><ResourceState resource={history}/><ul>{history.data?.results.map((e,i)=><li key={i}>{time(e.created_at)} · {e.actor} · {e.changes}</li>)}</ul>{history.data?.count===0&&<p>No access changes yet</p>}{history.data?.next&&<p>Showing the latest 50 changes</p>}</details></>}</Modal>;
}

export function JoinInvitation({token,session,refresh}:{token:string;session:Session;refresh:()=>Promise<void>}) {
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);const [ready,setReady]=useState(false);
  useEffect(()=>{window.history.replaceState(null,'','#invitation');},[]);
  async function prepare(){setBusy(true);setError('');try{await api('/api/invitations/prepare/','POST',{token});setReady(true);}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <main className="login"><div className="login-brand"><img src="/brand/logo.svg" alt="Your Company" width="150" height="49"/><span>CORPORATE DEVELOPMENT</span></div><section className="login-panel"><h1>Accept Invitation</h1><Feedback>{error}</Feedback>
    {!token?<p>Open the original invitation link to continue.</p>:session.user?<><p>Sign out first, then use the Google account that was invited.</p><button onClick={()=>{void api('/api/logout/','POST').then(refresh).catch(e=>setError(message(e)));}}>Sign Out</button></>:!session.googleConfigured?<p>Google sign-in requires IT configuration. Contact your CRM administrator before continuing.</p>:ready?<form action="/accounts/google/login/" method="post"><input type="hidden" name="csrfmiddlewaretoken" value={session.csrfToken}/><button className="primary wide">Continue with Google</button></form>:<><p>Accept using the Google email your administrator invited.</p><button className="primary wide" disabled={busy} onClick={()=>void prepare()}>{busy?'Checking…':'Continue'}</button></>}
    <p><a href="#dashboard">Return to Sign In</a></p></section></main>;
}
