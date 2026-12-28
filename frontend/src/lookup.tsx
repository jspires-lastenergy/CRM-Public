import {useEffect,useId,useRef,useState} from 'react';
import {Combobox} from '@base-ui/react/combobox';
import {usePopupContainer} from './controls';
import {Feedback,message} from './ui';

export type Option={id:string;name:string;detail?:string};
const CREATE='__create__';

// Type-ahead picker: matches appear under the box as you type; click or Enter to choose. Shares the popup look of Select.
export function Lookup({label,placeholder,selected,onSelect,load,create,disabled=false}:{label:string;placeholder:string;selected:Option|null;onSelect:(option:Option|null)=>void;load:(query:string)=>Promise<Option[]>;create?:{label:(query:string)=>string;run:(query:string)=>Promise<Option>};disabled?:boolean}) {
  const id=useId();const [q,setQ]=useState('');const [open,setOpen]=useState(false);const [options,setOptions]=useState<Option[]>([]);const [error,setError]=useState('');const [busy,setBusy]=useState(false);const [searching,setSearching]=useState(false);const [loadedFor,setLoadedFor]=useState<string|null>(null);
  const loader=useRef(load);loader.current=load;const input=useRef<HTMLInputElement>(null);const {anchor,container}=usePopupContainer();
  useEffect(()=>{if(!open)return;let current=true;setSearching(true);const timer=window.setTimeout(()=>{loader.current(q.trim()).then(found=>{if(current){setOptions(found);setLoadedFor(q.trim());setError('');}}).catch(e=>{if(current)setError(message(e));}).finally(()=>{if(current)setSearching(false);});},150);
    return()=>{current=false;window.clearTimeout(timer);};},[q,open]);
  const term=q.trim();// Offered only once the results for exactly this text are in, so a quick Enter never duplicates an existing record.
  const canCreate=!!create&&term.length>1&&!searching&&loadedFor===term&&!options.some(o=>o.name.toLowerCase()===term.toLowerCase());
  const items=canCreate?[...options,{id:CREATE,name:create!.label(term)}]:options;
  async function choose(option:Option|null){
    if(!option)return;
    if(option.id===CREATE&&create){setBusy(true);setError('');try{onSelect(await create.run(term));}catch(e){setError(message(e));return;}finally{setBusy(false);}}
    else onSelect(option);
    setQ('');setOpen(false);
  }
  if(selected)return <div className="lookup"><span className="lookup-label" id={id+'-label'}>{label}</span><div className="lookup-selected" aria-labelledby={id+'-label'}><div><strong>{selected.name}</strong>{selected.detail&&<span className="muted">{selected.detail}</span>}</div>{!disabled&&<button type="button" className="link-button" onClick={()=>{onSelect(null);window.setTimeout(()=>input.current?.focus());}}>Change</button>}</div></div>;
  return <div className="lookup" ref={anchor}>
    <Combobox.Root items={items} filter={null} value={null} onValueChange={option=>void choose(option as Option|null)} inputValue={q} onInputValueChange={(value,details)=>{if(details.reason!=='item-press'){setQ(value);setOpen(true);}}}
      open={open} onOpenChange={setOpen} itemToStringLabel={(option:Option)=>option.name} isItemEqualToValue={(a:Option,b:Option)=>a.id===b.id} autoHighlight disabled={disabled||busy}>
      <label className="lookup-label" htmlFor={id}>{label}</label>
      <Combobox.Input ref={input} id={id} className="lookup-input" placeholder={placeholder} autoComplete="off" onFocus={()=>setOpen(true)}/>
      <Feedback>{error}</Feedback>
      {container&&<Combobox.Portal container={container}>
        <Combobox.Positioner className="popup-positioner" sideOffset={4} align="start" collisionPadding={8} positionMethod="fixed">
          <Combobox.Popup className="popup" aria-busy={searching||undefined}>
            <Combobox.Empty className="popup-empty">{searching?'Searching…':term?'No matches':'Start typing to search'}</Combobox.Empty>
            <Combobox.List className="popup-list">
              {(option:Option)=><Combobox.Item key={option.id} value={option} className={'popup-item'+(option.id===CREATE?' popup-action':'')}><div>{option.id===CREATE?option.name:<strong>{option.name}</strong>}{option.detail&&<span className="popup-detail">{option.detail}</span>}</div></Combobox.Item>}
            </Combobox.List>
          </Combobox.Popup>
        </Combobox.Positioner>
      </Combobox.Portal>}
    </Combobox.Root>
  </div>;
}
