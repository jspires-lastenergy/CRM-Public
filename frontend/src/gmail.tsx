import {useState} from 'react';
import {api,type Activity} from './api';
import {Feedback,message,useResource} from './ui';

export type GmailStatus={configured:boolean;transport:'smtp'|'gmail';sending_enabled:boolean;connected:boolean;email:string};

export function DeliveryStatus({activity,onChanged}:{activity:Activity;onChanged:()=>void}) {
  const [error,setError]=useState('');const [busy,setBusy]=useState('');
  async function retry(id:string){setBusy(id);setError('');try{await api('/api/report-deliveries/'+id+'/retry/','POST',{});onChanged();}catch(e){setError(message(e));}finally{setBusy('');}}
  if(!activity.deliveries.length)return null;
  return <div className="delivery-status"><strong>Report Email</strong><Feedback>{error}</Feedback><ul>{activity.deliveries.map(d=><li key={d.id}>{d.recipient_name} — {({pending:'Queued',sending:'Sending / Awaiting Confirmation',sent:d.transport==='gmail'?'Accepted by Gmail':'Accepted by Mail Server',failed:'Not Sent — Review Connection or Permissions',unknown:'Delivery Uncertain — Operator Review Needed',blocked:'Blocked — Access or Address Changed'}[d.status]||d.status)}{d.can_retry&&<button type="button" disabled={!!busy} onClick={()=>retry(d.id)}>{busy===d.id?'Queuing…':'Retry Send'}</button>}</li>)}</ul></div>;
}

export function GmailSettings() {
  const status=useResource<GmailStatus>('/api/gmail/');
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  const result=new URLSearchParams(window.location.hash.split('?')[1]||'').get('gmail');
  async function connect(){setBusy(true);setError('');try{const response=await api<{url:string}>('/api/gmail/connect/','POST',{});window.location.assign(response.url);}catch(e){setError(message(e));setBusy(false);}}
  async function disconnect(){setBusy(true);setError('');try{await api('/api/gmail/','DELETE');status.reload();}catch(e){setError(message(e));}finally{setBusy(false);}}
  if(status.data&&!status.data.connected&&!status.data.configured&&!result)return null;
  return <details className="detail-section"><summary>Email Summary Settings</summary><div className="stack">
    <Feedback>{error||status.error}</Feedback>
    {result==='connected'&&<Feedback success>Gmail connected.</Feedback>}
    {(result==='failed'||result==='cancelled')&&<Feedback>Gmail wasn't connected. Try again with your company account.</Feedback>}
    {status.data?.connected?<><p>Send Summaries from <strong>{status.data.email}</strong>.</p><button type="button" disabled={busy} onClick={disconnect}>Disconnect Gmail</button></>:status.data?.configured?<><p>Connect your company Gmail to send activity summaries. The CRM won't read your inbox.</p><button type="button" disabled={busy} onClick={connect}>{busy?'Connecting…':'Connect Gmail'}</button></>:null}
    
  </div></details>;
}
