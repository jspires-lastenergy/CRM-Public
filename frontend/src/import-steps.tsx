// The import flow in three steps: Choose File, Check, Import. Shared by the Commercial Workbook and single-sheet imports.
export type ImportStage='choose'|'check'|'import'|'done';
const STEPS:[ImportStage,string][]=[['choose','Choose File'],['check','Check'],['import','Import']];

export function ImportSteps({stage}:{stage:ImportStage}) {
  const current=stage==='done'?STEPS.length:STEPS.findIndex(([key])=>key===stage);
  return <ol className="import-steps" aria-label="Import Steps">{STEPS.map(([key,label],index)=>{
    const state=index<current?'complete':index===current?'current':'upcoming';
    return <li key={key} className={state} aria-current={state==='current'?'step':undefined}><span className="step-mark" aria-hidden="true">{state==='complete'?'✓':index+1}</span>{label}{state==='complete'&&<span className="sr-only"> (Done)</span>}</li>;
  })}</ol>;
}

// What the import would do, per record type.
export function ResultCounts({rows}:{rows:{label:string;create:number;update:number;skip:number;error?:number}[]}) {
  if(!rows.length)return null;
  return <div className="table-wrap import-results" tabIndex={0}><table><caption className="sr-only">Check Results</caption><thead><tr><th>Records</th><th>New</th><th>Updated</th><th>Unchanged</th>{rows.some(r=>r.error!==undefined)&&<th>Problems</th>}</tr></thead>
    <tbody>{rows.map(r=><tr key={r.label}><th scope="row">{r.label}</th><td className={r.create?'':'zero-count'}>{r.create.toLocaleString()}</td><td className={r.update?'':'zero-count'}>{r.update.toLocaleString()}</td><td className="zero-count">{r.skip.toLocaleString()}</td>{r.error!==undefined&&<td className={r.error?'overdue-text':'zero-count'}>{r.error.toLocaleString()}</td>}</tr>)}</tbody></table></div>;
}

// The one place to act: check again after a change, then import. Nothing is saved before Import.
export function ImportBar({stage,busy,ready=true,checked,blocked,changes,resultCount,recheck,commit,noun}:{stage:ImportStage;busy:boolean;ready?:boolean;checked:boolean;blocked:boolean;changes:number;resultCount:number;recheck:()=>void;commit:()=>void;noun:string}) {
  if(stage==='done')return <div className="import-bar done" role="status"><p><strong>Import complete.</strong> {resultCount.toLocaleString()} {resultCount===1?'record':'records'} created or updated.</p><a className="button-link" href="#deal-tracker">Open Deal Tracker</a></div>;
  if(stage==='check')return <div className="import-bar"><p>{busy?'Checking the file against the CRM…':checked?'You changed the matching. Check again to see what the import will do.':'Check the file to see what the import will do.'}</p><button className="primary" disabled={busy||!ready} onClick={recheck}>{busy?'Checking…':checked?'Check Again':'Check File'}</button></div>;
  if(blocked)return <div className="import-bar"><p>Fix the problems listed above in the file, then choose it again.</p><button className="primary" disabled>Import {noun}</button></div>;
  if(!changes)return <div className="import-bar"><p>Nothing to import: everything in this file is already in the CRM.</p></div>;
  return <div className="import-bar"><p>Nothing is saved until you import. {changes.toLocaleString()} {changes===1?'record':'records'} will be created or updated.</p><button className="primary" disabled={busy} onClick={commit}>{busy?'Importing…':'Import '+noun}</button></div>;
}
