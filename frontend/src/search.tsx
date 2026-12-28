import {useEffect,useRef,useState} from 'react';
import {Combobox} from '@base-ui/react/combobox';
import {api} from './api';

type Hit={id:string;name:string;detail:string;organization?:string;route:string};
type Results={organizations:Omit<Hit,'route'>[];contacts:Omit<Hit,'route'>[]};
const GROUPS:[keyof Results,string,(hit:Omit<Hit,'route'>)=>string][]=[
  ['organizations','Organizations',hit=>'organization/'+hit.id],
  ['contacts','Contacts',hit=>'contacts?contact='+hit.id],
];

// Header search: type two characters, arrow through matches, Enter to open. "/" focuses it from anywhere.
export function GlobalSearch() {
  const [q,setQ]=useState('');const [results,setResults]=useState<Results|null>(null);const [open,setOpen]=useState(false);const input=useRef<HTMLInputElement>(null);
  useEffect(()=>{const term=q.trim();if(term.length<2){setResults(null);return;}let current=true;
    const timer=window.setTimeout(()=>{api<Results>('/api/search/?q='+encodeURIComponent(term)).then(r=>{if(current)setResults(r);}).catch(()=>{if(current)setResults({organizations:[],contacts:[]});});},200);
    return()=>{current=false;window.clearTimeout(timer);};},[q]);
  useEffect(()=>{const focus=(e:globalThis.KeyboardEvent)=>{const target=e.target as HTMLElement;if(e.key==='/'&&!e.ctrlKey&&!e.metaKey&&!['INPUT','TEXTAREA','SELECT'].includes(target.tagName)&&!target.isContentEditable){e.preventDefault();input.current?.focus();}};
    window.addEventListener('keydown',focus);return()=>window.removeEventListener('keydown',focus);},[]);
  const groups=results?GROUPS.map(([key,label,route])=>({value:label,items:results[key].map(hit=>({...hit,route:route(hit)}))})).filter(g=>g.items.length):[];
  const show=open&&!!results&&q.trim().length>=2;
  function go(hit:Hit|null){if(!hit)return;window.location.hash=hit.route;setQ('');setResults(null);setOpen(false);input.current?.blur();}
  return <div className="global-search">
    <Combobox.Root items={groups} filter={null} value={null} onValueChange={hit=>go(hit as Hit|null)} inputValue={q} onInputValueChange={(value,details)=>{if(details.reason!=='item-press'){setQ(value);setOpen(true);}}}
      open={show} onOpenChange={setOpen} itemToStringLabel={(hit:Hit)=>hit.name} isItemEqualToValue={(a:Hit,b:Hit)=>a.route===b.route} autoHighlight>
      <Combobox.Input ref={input} aria-label="Search CRM" placeholder="Search" autoComplete="off"/>
      <Combobox.Portal>
        <Combobox.Positioner className="popup-positioner" sideOffset={6} align="end" collisionPadding={8} positionMethod="fixed">
          <Combobox.Popup className="popup search-popup" aria-label="Search Results">
            <Combobox.Empty className="popup-empty">{results&&!groups.length?'No matches':''}</Combobox.Empty>
            <Combobox.List className="popup-list">
              {(group:{value:string;items:Hit[]})=><Combobox.Group key={group.value} items={group.items} className="popup-group">
                <Combobox.GroupLabel className="popup-group-label">{group.value}</Combobox.GroupLabel>
                <Combobox.Collection>{(hit:Hit)=><Combobox.Item key={hit.route} value={hit} className="popup-item"><div><strong>{hit.name}</strong>{hit.detail&&<span className="popup-detail">{hit.detail}</span>}</div></Combobox.Item>}</Combobox.Collection>
              </Combobox.Group>}
            </Combobox.List>
          </Combobox.Popup>
        </Combobox.Positioner>
      </Combobox.Portal>
    </Combobox.Root>
  </div>;
}
