import type {User,Organization} from './api';
export type Owner={id:number;name:string;can_receive_email:boolean};
export type Stage={key:string;name:string;position:number;is_closed:boolean};
export type Contact={id:string;created_by:number;organization:string;organization_name:string;organization_tracker_id:string;owner_name:string;last_touched:string|null;name:string;job_title:string;email:string;phone:string;email_basis:string;email_verification:string;email_confidence:string;phone_basis:string;phone_verification:string;phone_confidence:string;location:string;notes:string;legacy_fields:Record<string,string>;is_active:boolean;version:number};
export type NextAction={id:string;activity:string|null;opportunity:string|null;opportunity_title:string|null;organization:string;organization_name:string;contact:string|null;contact_name:string|null;title:string;assigned_to:number;assigned_to_name:string;due_date:string;status:'open'|'completed'|'cancelled';is_overdue:boolean;version:number;request_id:string};
export type Shared={owners:Owner[];stages:Stage[];user:User;canWrite:boolean};
export type Filters={q:string;lead:string;stage:string;follow_up:string;record_type:string};
export type SavedView={id:number;name:string;filters:Partial<Filters>&{owner?:string;stale?:string;sort?:string}};
export type Options={record_types:string[];segments:string[];lead_names:string[];workbook_lists:Record<string,string[]>};
export type {Organization};
export const SUBSEGMENTS=['Data Center','Hyperscaler','Advanced Manufacturing','Mining','Thermal Retrofit','Utilities & IPP','Oil & Gas','Project Developers','Government & National Labs'];

export type Opportunity={id:string;created_by:number;organization:string;organization_name:string;title:string;portfolio:string;stage:string;stage_name:string;lead:number|null;lead_name:string;support:number[];support_names:string[];record_type:string;segment:string;market:string;tier:string;instrument:string;project_site:string;next_step:string;follow_up_date:string|null;notes:string;latitude:string|null;longitude:string|null;location_label:string;legacy_fields:Record<string,string>;legacy_lead:string;legacy_support:string;source:string;external_id:string;version:number;last_interaction:string|null;next_due:string|null;is_stale:boolean};
