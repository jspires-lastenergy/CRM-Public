import {useState} from 'react';
import {ResourceState,useResource} from './ui';
import {titleCase} from './copy';
import {Select} from './controls';

type Event={id:string;kind:'activity'|'follow_up';activity_type:string|null;title:string;day:string;occurred_at:string|null;all_day:boolean;organization:string;organization_name:string;activity:string|null;status:string;person:string};
type CalendarData={month:string;today:string;grid_start:string;grid_end:string;time_zone:string;scope:string;google_connected:boolean;events:Event[]};
const dayDate=(day:string)=>new Date(day+'T12:00:00Z');
const dateLabel=(day:string)=>dayDate(day).toLocaleDateString(undefined,{timeZone:'UTC',month:'long',day:'numeric',year:'numeric'});

export function Calendar() {
  const [month,setMonth]=useState('');const [scope,setScope]=useState('mine');const [completed,setCompleted]=useState(false);const [selected,setSelected]=useState('');
  const resource=useResource<CalendarData>('/api/calendar/?'+new URLSearchParams({month,scope,include_completed:String(completed)}),{keep:true});const data=resource.data;
  const currentMonth=month||data?.month||'';
  const activeDay=selected||(data?(data.today.startsWith(data.month)?data.today:data.month+'-01'):'');
  const events=data?.events||[];
  const days=data?Array.from({length:42},(_,i)=>{const d=dayDate(data.grid_start);d.setUTCDate(d.getUTCDate()+i);return d.toISOString().slice(0,10);}):[];
  return <><div className="page-heading"><h1>Calendar</h1><label className="heading-filter">Month<input aria-label="Month" type="month" min="1900-01" max="2199-12" value={currentMonth} onChange={e=>{if(e.target.value){setMonth(e.target.value);setSelected('');}}}/></label></div>
    <div className="filter-bar"><Select label="Calendar Scope" aria-label="Calendar Scope" value={scope} onChange={v=>setScope(v)}><option value="mine">My Calendar</option><option value="team">Team Calendar</option></Select><label className="check-label"><input type="checkbox" checked={completed} onChange={e=>setCompleted(e.target.checked)}/>Include Completed Next Steps</label></div><ResourceState resource={resource}/>{resource.error&&<button onClick={()=>{setMonth('');setSelected('');}}>Return to Current Month</button>}
    {data&&<>
      <p className="calendar-context">{data.time_zone}</p>
      <div className="calendar-grid" role="grid" aria-label="CRM Calendar" aria-busy={resource.loading}><div className="calendar-week" role="row">{['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map(day=><div key={day} role="columnheader">{day}</div>)}</div>{Array.from({length:6},(_,week)=><div className="calendar-week" role="row" key={week}>{days.slice(week*7,week*7+7).map(day=>{const items=events.filter(e=>e.day===day);return <div role="gridcell" key={day} className={'calendar-cell'+(day.startsWith(data.month)?'':' outside-month')+(day===data.today?' calendar-today':'')}><button aria-pressed={activeDay===day} onClick={()=>setSelected(day)}><span className="sr-only">{dateLabel(day)+', '+items.length+(items.length===1?' Item':' Items')}</span><span className="calendar-date" aria-hidden="true">{Number(day.slice(-2))}</span><span className="calendar-count" aria-hidden="true">{items.length||''}</span><span className="calendar-chips" aria-hidden="true">{items.slice(0,2).map(item=><span key={item.id} className={'calendar-chip '+item.kind}>{item.kind==='follow_up'?'Due: ':''}{item.title}</span>)}{items.length>2&&<span className="calendar-more">+{items.length-2} More</span>}</span></button></div>;})}</div>)}</div>
      <section className="detail-section" aria-label="Selected Day Agenda"><div className="section-heading"><h2>{dateLabel(activeDay)}</h2><label>Selected Date<input aria-label="Selected Date" type="date" min="1900-01-01" max="2199-12-31" value={activeDay} onChange={e=>{if(e.target.value){setSelected(e.target.value);if(e.target.value.slice(0,7)!==currentMonth)setMonth(e.target.value.slice(0,7));}}}/></label></div><ul className="calendar-agenda">{events.filter(e=>e.day===activeDay).map(item=><li key={item.id}><span className="calendar-event-time">{item.all_day?'All Day':new Date(item.occurred_at!).toLocaleTimeString(undefined,{timeZone:data.time_zone,hour:'numeric',minute:'2-digit'})}</span><div><a href={'#organization/'+item.organization+(item.activity?'?activity='+item.activity:'')}>{item.title}</a><p className="muted">{item.organization_name} · {item.person} · {item.kind==='follow_up'?'Next Step':'Activity'} · {titleCase(item.status)}</p></div></li>)}</ul>{!events.some(e=>e.day===activeDay)&&<p className="empty bordered">Nothing on this date</p>}</section>
    </>}
  </>;
}
