// Shared pieces of the import previews: field changes to existing records and near-match review.
import {Select} from './controls';
export type Change={label:string;from:unknown;to:unknown};
export type Match={id:string;name:string;possible:boolean;reason:string;separate:boolean;key?:string;source?:string};

const show=(value:unknown)=>{const text=Array.isArray(value)?value.join(', '):String(value);return text.length>120?text.slice(0,120)+'…':text;};

export function Changes({changes}:{changes?:Record<string,Change>}) {
  const items=Object.values(changes||{});
  if(!items.length)return null;
  return <ul className="change-list">{items.map(c=><li key={c.label}><strong>{c.label}:</strong> {c.from===''||c.from==null?<span className="muted">Empty</span>:show(c.from)} → {show(c.to)}</li>)}</ul>;
}

export function PossibleMatches<K extends string|number>({rows,separate,toggle,disabled}:{rows:{key:K;name:string;match:Match}[];separate:K[];toggle:(key:K,isNew:boolean)=>void;disabled:boolean}) {
  if(!rows.length)return null;
  return <section className="possible-matches"><h3>Possible Matches</h3><p className="muted">These look like organizations already in the CRM. A match updates that organization instead of adding a duplicate. Choose Create New if it is a different company, then preview again.</p>
    <div className="table-wrap" tabIndex={0}><table><thead><tr><th>In File</th><th>In CRM</th><th>Why</th><th>Use As</th></tr></thead><tbody>{rows.map(r=><tr key={String(r.key)}><td>{r.name}</td><td><a href={'#organization/'+r.match.id} target="_blank" rel="noreferrer">{r.match.name}</a></td><td>{r.match.reason}</td>
      <td><Select aria-label={'Match for '+r.name} value={separate.includes(r.key)?'new':'same'} disabled={disabled} onChange={v=>toggle(r.key,v==='new')}><option value="same">Same Organization (Update)</option><option value="new">Different Company (Create New)</option></Select></td></tr>)}</tbody></table></div></section>;
}
