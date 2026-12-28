import React,{useCallback,useEffect,useState,type FormEvent} from 'react';
import {createRoot} from 'react-dom/client';
import {api,loadSession,type Session} from './api';
import type {Owner,Stage,Shared} from './types';
import {Feedback,message} from './ui';
import {OrganizationList,OrganizationDetail,Contacts} from './crm-pages';
import {DataTransfer,EMAIL_STAGING,EmailStaging,EmailStagingReview} from './workspace-pages';
import {Dashboard} from './dashboard';
import {titleCase} from './copy';
import {Activities} from './activities';
import {Calendar} from './calendar';
import {ManageAccess,JoinInvitation} from './access';
import {OpportunityRedirect} from './accounts';
import {GlobalSearch} from './search';
import {RecentlyDeleted} from './deletion';
import './styles.css';

function SignIn({session,refresh}:{session:Session;refresh:()=>Promise<void>}) {
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const data=new FormData(e.currentTarget);setBusy(true);setError('');try{await api('/api/dev-login/','POST',Object.fromEntries(data));await refresh();}catch(e){setError(message(e));}finally{setBusy(false);}}
  return <main className="login"><div className="login-brand"><img src="/brand/logo.svg" alt="Your Company" width="150" height="49"/><span>CORPORATE DEVELOPMENT</span></div><section className="login-panel"><h1>Sign In</h1><Feedback>{error}</Feedback>
    {session.googleConfigured?<form action="/accounts/google/login/" method="post"><input type="hidden" name="csrfmiddlewaretoken" value={session.csrfToken}/><button className="primary wide">Continue with Google</button></form>:null}
    {session.devLoginEnabled&&<form onSubmit={submit} className="stack dev-form"><h2>Development Sign-In</h2><label>Username<input name="username" autoComplete="username" required autoFocus/></label><label>Password<input name="password" type="password" autoComplete="current-password" required/></label><button className="primary" disabled={busy}>{busy?'Signing In…':'Sign In'}</button></form>}
    {!session.devLoginEnabled&&<p className="muted">Need access? Contact your CRM administrator.</p>}
  </section></main>;
}
function App() {
  const [invitationToken,setInvitationToken]=useState(()=>window.location.hash.startsWith('#join=')?window.location.hash.slice(6):'');
  const [session,setSession]=useState<Session|null>(null);const [fatal,setFatal]=useState('');const [error,setError]=useState('');const [owners,setOwners]=useState<Owner[]>([]);const [stages,setStages]=useState<Stage[]>([]);const [hash,setHash]=useState(()=>window.location.hash.slice(1));
  const refresh=useCallback(async()=>{try{setSession(await loadSession());setFatal('');}catch(e){setFatal(message(e));}},[]);
  useEffect(()=>{void refresh();const check=()=>{void refresh();};window.addEventListener('session-check',check);return()=>window.removeEventListener('session-check',check);},[refresh]);
  useEffect(()=>{const change=()=>{const fragment=window.location.hash.slice(1);setHash(fragment);if(fragment.startsWith('join='))setInvitationToken(fragment.slice(5));else if(fragment!=='invitation')setInvitationToken('');setError('');window.scrollTo(0,0);};window.addEventListener('hashchange',change);return()=>window.removeEventListener('hashchange',change);},[]);
  useEffect(()=>{if(!session?.user){setOwners([]);setStages([]);return;}let current=true;Promise.all([api<Owner[]>('/api/users/'),api<Stage[]>('/api/stages/')]).then(([users,values])=>{if(current){setOwners(users);setStages(values);}}).catch(e=>{if(current)setError(message(e));});return()=>{current=false;};},[session]);
  if(fatal)return <main className="login"><Feedback>{fatal}</Feedback><button onClick={()=>void refresh()}>Retry Connection</button></main>;
  if(!session)return <main className="login" role="status">Connecting…</main>;
  const banner=session.environment!=='production'?<div className="environment">{session.environment.toUpperCase()}{session.environment==='development'?' · Local Environment':' · Test Data Only'}</div>:null;
  if(invitationToken||hash==='invitation')return <>{banner}<JoinInvitation token={invitationToken} session={session} refresh={refresh}/></>;
  if(!session.user)return <>{banner}<SignIn session={session} refresh={refresh}/></>;
  const [rawPath,query='']=hash.split('?');const parts=rawPath.split('/');const legacy=/^[0-9a-f-]{36}$/i.test(rawPath);
  const route=legacy?'organization':parts[0]||'dashboard';const id=legacy?rawPath:parts[1];const canWrite=session.user.capabilities.includes('organization.write');
  const shared:Shared={owners,stages,user:session.user,canWrite};
  const tabs=[['dashboard','Dashboard'],['deal-tracker','Deal Tracker'],['contacts','Contacts'],['activity-log','Activity Log'],['calendar','Calendar'],...(canWrite?[['emails',EMAIL_STAGING],['data-transfer','Data Transfer']]:[]),...(session.user.capabilities.includes('user.manage')?[['access','Manage Access']]:[])];
  const section=route==='deleted'?'access':route==='inbox'?'emails':route==='imports'?'data-transfer':['organization','opportunity','organizations','key-accounts','channel-partnerships'].includes(route)?'deal-tracker':['activity-log','activities','actions'].includes(route)?'activity-log':route;
  async function signOut(){try{await api('/api/logout/','POST');await refresh();}catch(e){setError(message(e));}}
  let content;
  if(route==='organization'&&id)content=<OrganizationDetail key={id+'?'+query} id={id} shared={shared} query={query}/>;
  else if(route==='opportunity'&&id)content=<OpportunityRedirect key={id} id={id}/>;
  else if(['deal-tracker','organizations','key-accounts','channel-partnerships'].includes(route))content=<OrganizationList key={query} shared={shared} query={query}/>;
  else if(route==='access'&&session.user.capabilities.includes('user.manage'))content=<ManageAccess refresh={refresh}/>;
  else if(route==='deleted'&&session.user.capabilities.includes('user.manage'))content=<RecentlyDeleted/>;
  else if(route==='calendar')content=<Calendar/>;
  else if(route==='contacts')content=<Contacts key={query} shared={shared} query={query}/>;
  else if(['dashboard','reports'].includes(route))content=<Dashboard shared={shared}/>;
  else if(['activity-log','activities','actions'].includes(route))content=<Activities key={query} shared={shared} query={query}/>;
  else if(['data-transfer','imports'].includes(route)&&canWrite)content=<DataTransfer shared={shared}/>;
  else if(['emails','inbox'].includes(route)&&canWrite)content=id?<EmailStagingReview key={id} id={id} shared={shared}/>:<EmailStaging shared={shared}/>;
  else content=<><h1>Page Unavailable</h1><p>Return to <a href="#deal-tracker">Deal Tracker</a>.</p></>;
  return <>{banner}<div className="app-shell"><header className="app-header"><a className="brand" href="#dashboard" aria-label="Corporate Development"><img src="/brand/logo.svg" alt="Your Company" width="132" height="43"/><span>CORPORATE DEVELOPMENT</span></a>
    <nav aria-label="Main">{tabs.map(([key,title])=><a key={key} href={'#'+key} className={'nav-link'+(section===key?' active':'')} aria-current={section===key?'page':undefined}><span>{titleCase(title)}</span></a>)}</nav>
    <GlobalSearch/><div className="account"><strong>{session.user.name}</strong><span>{titleCase(session.user.role)}</span><button onClick={()=>void signOut()}>Sign Out</button></div></header>
    <main className={'workspace'+(['deal-tracker','contacts','activity-log'].includes(section)&&!id?' full-width':'')}><div className="page-content"><Feedback>{error}</Feedback>{content}</div></main>
  </div></>;
}
createRoot(document.getElementById('root')!).render(<React.StrictMode><App/></React.StrictMode>);
