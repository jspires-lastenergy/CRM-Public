// Shared dropdowns. Every choice list in the CRM uses Select, and every type-ahead box uses the Autocomplete-based
// pickers in lookup.tsx and search.tsx, so they look and behave the same everywhere. Popups render outside scrolling
// tables and panels (so they are never cut off) and flip above the field when there is no room below.
import {Children,isValidElement,useLayoutEffect,useRef,useState,type ReactNode,type ReactElement} from 'react';
import {Select as Base} from '@base-ui/react/select';
import {Autocomplete} from '@base-ui/react/autocomplete';

type Item={value:string;label:string;disabled?:boolean};
type Group={label:string;items:Item[]};

const text=(node:ReactNode):string=>Children.toArray(node).map(child=>typeof child==='string'||typeof child==='number'?String(child):isValidElement<{children?:ReactNode}>(child)?text(child.props.children):'').join('');

// Reads <option> and <optgroup> children, so a native select converts by changing only the tag.
function read(children:ReactNode):(Item|Group)[] {
  const out:(Item|Group)[]=[];
  Children.forEach(children,child=>{
    if(!isValidElement(child))return;
    const element=child as ReactElement<{value?:string|number;label?:string;disabled?:boolean;children?:ReactNode}>;
    if(element.type==='option'){const label=text(element.props.children);out.push({value:element.props.value===undefined?label:String(element.props.value),label,disabled:element.props.disabled});}
    else if(element.type==='optgroup')out.push({label:element.props.label||'',items:read(element.props.children).filter((i):i is Item=>'value' in i)});
    else out.push(...read(element.props.children));
  });
  return out;
}

// Popups inside a modal dialog must render inside it: the dialog sits in the browser's top layer, above the page.
export function usePopupContainer() {
  const anchor=useRef<HTMLDivElement>(null);const [container,setContainer]=useState<HTMLElement|null>(null);
  useLayoutEffect(()=>{setContainer(anchor.current?.closest('dialog')||document.body);},[]);
  return {anchor,container};
}

export const Chevron=()=><svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m3 4.5 3 3 3-3"/></svg>;
const Check=()=><svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m3 7.5 2.5 2.5L11 4.5"/></svg>;

type SelectProps={
  children:ReactNode;label?:ReactNode;'aria-label'?:string;className?:string;id?:string;
  value?:string|number;defaultValue?:string|number;onChange?:(value:string)=>void;
  name?:string;required?:boolean;disabled?:boolean;
};

export function Select({children,label,className,id,value,defaultValue,onChange,name,required,disabled,...rest}:SelectProps) {
  const entries=read(children);const flat=entries.flatMap(e=>'items' in e?e.items:[e]);
  // Like a native select, an uncontrolled list without a default starts on its first option.
  if(value===undefined&&defaultValue===undefined)defaultValue=flat.find(item=>!item.disabled)?.value;
  const {anchor,container}=usePopupContainer();
  const row=(item:Item)=><Base.Item key={item.value} value={item.value} label={item.label} disabled={item.disabled} className="popup-item"><Base.ItemText>{item.label}</Base.ItemText><Base.ItemIndicator className="popup-check"><Check/></Base.ItemIndicator></Base.Item>;
  return <div ref={anchor} className={'field'+(className?' '+className:'')}>
    <Base.Root items={flat} value={value===undefined?undefined:String(value)} defaultValue={defaultValue===undefined?undefined:String(defaultValue)}
      onValueChange={next=>onChange?.(next==null?'':String(next))} name={name} required={required} disabled={disabled} modal={false}>
      {label&&(rest['aria-label']?<span className="field-label" aria-hidden="true">{label}</span>:<Base.Label className="field-label">{label}</Base.Label>)}
      <Base.Trigger id={id} className="select-trigger" aria-label={rest['aria-label']}>
        <Base.Value className="select-value"/>
        <Base.Icon className="select-icon"><Chevron/></Base.Icon>
      </Base.Trigger>
      {container&&<Base.Portal container={container}>
        <Base.Positioner className="popup-positioner" sideOffset={4} align="start" alignItemWithTrigger={false} collisionPadding={8} positionMethod="fixed">
          <Base.Popup className="popup select-popup">
            <Base.List className="popup-list">
              {entries.map(entry=>'items' in entry
                ?<Base.Group key={'group:'+entry.label} className="popup-group"><Base.GroupLabel className="popup-group-label">{entry.label}</Base.GroupLabel>{entry.items.map(row)}</Base.Group>
                :row(entry))}
            </Base.List>
          </Base.Popup>
        </Base.Positioner>
      </Base.Portal>}
    </Base.Root>
  </div>;
}

// A text box with suggestions (replaces <datalist>): any text is allowed, and known values appear as you type.
export function Suggest({items,name,defaultValue,value,onChange,placeholder,maxLength,...rest}:{items:string[];name?:string;defaultValue?:string;value?:string;onChange?:(value:string)=>void;placeholder?:string;maxLength?:number;'aria-label'?:string}) {
  const {anchor,container}=usePopupContainer();
  const [own,setOwn]=useState(defaultValue||'');const [wanted,setWanted]=useState(false);const text=value??own;
  // The list opens only when it offers something other than what is already typed.
  const query=text.trim().toLowerCase();const matches=items.filter(item=>item.toLowerCase().includes(query)&&item.toLowerCase()!==query);
  return <div ref={anchor} className="suggest">
    <Autocomplete.Root items={matches} filter={null} value={text} onValueChange={next=>{setOwn(next);onChange?.(next);}} open={wanted&&matches.length>0} onOpenChange={setWanted}>
      <Autocomplete.Input name={name} placeholder={placeholder} maxLength={maxLength} aria-label={rest['aria-label']} autoComplete="off" onFocus={()=>setWanted(true)}/>
      {container&&<Autocomplete.Portal container={container}>
        <Autocomplete.Positioner className="popup-positioner" sideOffset={4} align="start" collisionPadding={8} positionMethod="fixed">
          <Autocomplete.Popup className="popup suggest-popup">
            <Autocomplete.List className="popup-list">{(item:string)=><Autocomplete.Item key={item} value={item} className="popup-item">{item}</Autocomplete.Item>}</Autocomplete.List>
          </Autocomplete.Popup>
        </Autocomplete.Positioner>
      </Autocomplete.Portal>}
    </Autocomplete.Root>
  </div>;
}
