import {useEffect,useRef,useState} from 'react';
import {api} from './api';
import {LegacyFields} from './dashboard';
import type {Shared} from './types';
import {Feedback,Pagination,message} from './ui';
import {Changes,PossibleMatches,type Change,type Match} from './import-review';
import {Select} from './controls';
import {ImportBar,ResultCounts,type ImportStage} from './import-steps';

type Mapping={stage_mapping:Record<string,string>;owner_mapping:Record<string,number|null>;separate?:string[]};
export type WorkbookBatch={id:string;source:string;filename:string;status:string;mapping:Mapping;counts:Record<string,Record<string,number>>;source_counts:Record<string,number>;portfolios:Record<string,number>;error_count:number;warning_count:number;errors:{sheet:string;row:number;message:string}[];warnings:{sheet:string;row:number;message:string}[];kind:string;page:number;count:number;records:{id:string;name?:string;action:string;row?:number;values?:Record<string,unknown>;changes?:Record<string,Change>}[];result_count:number;possible_matches?:{name:string;match:Match}[]};
const KINDS:[string,string][]=[['organizations','Organizations'],['opportunities','Opportunities'],['contacts','Contacts'],['activities','Activities']];

// The Commercial Workbook: checked as soon as it is read, so the first thing shown is what the import would do.
export function WorkbookReview({shared,initial,onStage}:{shared:Shared;initial:WorkbookBatch;onStage:(stage:ImportStage)=>void}) {
  const [batch,setBatch]=useState<WorkbookBatch>(initial);const [mapping,setMapping]=useState<Mapping>(initial.mapping);const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  async function update(action:'preview'|'commit'){setBusy(true);setError('');try{setBatch(await api<WorkbookBatch>('/api/workbook-imports/'+batch.id+'/'+action+'/','POST',action==='preview'?{mapping}:{}));}catch(e){setError(message(e));}finally{setBusy(false);}}
  async function page(kind:string,value:number){setBusy(true);setError('');try{setBatch(await api<WorkbookBatch>('/api/workbook-imports/'+batch.id+'/?kind='+kind+'&page='+value));}catch(e){setError(message(e));}finally{setBusy(false);}}
  const started=useRef(false);
  useEffect(()=>{if(!started.current&&initial.status!=='previewed'&&initial.status!=='committed'){started.current=true;void update('preview');}
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[]);
  const clean=JSON.stringify(mapping)===JSON.stringify(batch.mapping);const checked=batch.status==='previewed'||batch.status==='committed';
  const changes=Object.values(batch.counts).reduce((total,c)=>total+(c.create||0)+(c.update||0),0);
  const stage:ImportStage=batch.status==='committed'?'done':checked&&clean?'import':'check';
  useEffect(()=>onStage(stage),[stage,onStage]);
  return <div className="import-review">
    <div className="import-file"><div><strong>{batch.filename}</strong><span className="muted">Commercial Workbook · {Object.entries(batch.source_counts).map(([name,count])=>count.toLocaleString()+' '+name).join(' · ')}</span></div></div>
    <Feedback>{error}</Feedback>
    {!checked&&<p className="import-checking" role="status">{busy?'Checking the workbook against the CRM…':'Not checked yet.'}</p>}
    {checked&&<>
      <ResultCounts rows={KINDS.filter(([kind])=>batch.counts[kind]).map(([kind,label])=>({label,create:batch.counts[kind].create||0,update:batch.counts[kind].update||0,skip:batch.counts[kind].skip||0}))}/>
      {batch.error_count>0&&<Feedback>{batch.error_count.toLocaleString()} {batch.error_count===1?'row has a problem':'rows have problems'} that must be fixed in the file before importing. See Problems and Warnings below.</Feedback>}
    </>}
    {batch.status!=='committed'&&<>
      <PossibleMatches rows={(batch.possible_matches||[]).map(m=>({key:m.match.key||m.name,name:m.name,match:m.match}))} separate={mapping.separate||[]} disabled={busy} toggle={(key,isNew)=>{const current=mapping.separate||[];setMapping({...mapping,separate:isNew?[...current,key]:current.filter(k=>k!==key)});}}/>
      <details className="import-section"><summary>Stage Matching <span className="muted">How the workbook's S-codes map to CRM stages</span></summary><div className="mapping-grid">{Object.entries(mapping.stage_mapping).map(([source,value])=><Select label={source||'(Blank)'} key={source} value={value} onChange={v=>setMapping({...mapping,stage_mapping:{...mapping.stage_mapping,[source]:v}})}>{shared.stages.map(s=><option key={s.key} value={s.key}>{s.name}</option>)}</Select>)}</div></details>
      <details className="import-section"><summary>Employee Matching <span className="muted">Which CRM account each Lead and Support name belongs to</span></summary><div className="mapping-grid">{Object.entries(mapping.owner_mapping).map(([source,value])=><Select label={source} key={source} value={value||''} onChange={v=>setMapping({...mapping,owner_mapping:{...mapping.owner_mapping,[source]:v?Number(v):null}})}><option value="">Unassigned — Keep Source Name</option>{shared.owners.map(u=><option key={u.id} value={u.id}>{u.name}</option>)}</Select>)}</div></details>
    </>}
    {(batch.error_count>0||batch.warning_count>0)&&<details className="import-section" open={batch.error_count>0}><summary>Problems and Warnings <span className="muted">{batch.error_count} {batch.error_count===1?'problem':'problems'} · {batch.warning_count} {batch.warning_count===1?'warning':'warnings'}</span></summary><ul className="import-issues">{[...batch.errors.map(i=>({...i,kind:'Problem'})),...batch.warnings.map(i=>({...i,kind:'Warning'}))].map((item,i)=><li key={i}><strong>{item.kind}</strong> {item.sheet} · Row {item.row}: {item.message}</li>)}</ul>{(batch.error_count>100||batch.warning_count>100)&&<p className="muted">Showing the first 100 of each.</p>}</details>}
    {checked&&<details className="import-section"><summary>Each Record <span className="muted">Row by row, with the fields that would change</span></summary>
      <div className="section-heading"><Select label="Show" className="import-kind" value={batch.kind} disabled={busy} onChange={v=>void page(v,1)}>{KINDS.map(([key,label])=><option key={key} value={key}>{label}</option>)}</Select><span className="muted">{batch.count.toLocaleString()} {batch.count===1?'Record':'Records'}</span></div>
      <div className="table-wrap" tabIndex={0} aria-busy={busy}><table><thead><tr><th>Source Row</th><th>Record</th><th>Result</th><th>Details</th></tr></thead><tbody>{batch.records.map(r=><tr key={r.id}><td>{r.row||'—'}</td><td>{r.name||String(r.values?.title||r.values?.name||r.id)}</td><td className="capitalize">{r.action}</td><td><Changes changes={r.changes}/><details><summary>View Fields</summary><dl>{Object.entries(r.values||{}).filter(([key])=>key!=='legacy_fields').map(([key,value])=><div key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{typeof value==='object'?JSON.stringify(value):String(value??'—')}</dd></div>)}</dl><LegacyFields fields={(r.values?.legacy_fields as Record<string,string>)||{}}/></details></td></tr>)}</tbody></table></div>
      <Pagination page={batch.page} next={batch.page*50<batch.count} previous={batch.page>1} change={value=>void page(batch.kind,value)}/>
    </details>}
    <ImportBar stage={stage} busy={busy} checked={checked} blocked={batch.error_count>0} changes={changes} resultCount={batch.result_count} recheck={()=>void update('preview')} commit={()=>void update('commit')} noun="Workbook"/>
  </div>;
}
