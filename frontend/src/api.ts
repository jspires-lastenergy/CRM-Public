export type User = {id: number; name: string; role: string; capabilities: string[]};
export type Session = {csrfToken: string; environment: string; devLoginEnabled: boolean; googleConfigured: boolean; user: User | null};
// The Deal Tracker's calculated columns, computed on the server with the workbook's formulas.
export type WorkbookValues = {outreach_level:number; milestones:Record<string,number>; days_since:number|null; stale:number; overdue:number};
export type Organization = {id: string; tracker_id:string; first_touch:string|null; outreach_level:number|null; name: string; website: string; locations:string[]; subsegment:string; notes:string; legacy_fields:Record<string,string>; owner: number; owner_name: string; lead:number|null; lead_name:string; legacy_lead:string; legacy_support:string; support:number[]; support_names:string[]; stage: string; stage_name: string; record_type:string; segment:string; market:string; tier:string; instrument:string; project_site:string; next_step:string; follow_up_date:string|null; latitude:string|null; longitude:string|null; location_label:string; next_due_date: string | null; last_interaction:string|null; is_stale:boolean; workbook:WorkbookValues; created_by:number; created_at: string; updated_at: string; version: number};
export type Activity = {id: string; author:number; opportunity:string|null; opportunity_title:string|null;portfolio:string|null;performer_name:string;date_only:boolean;milestone:string; organization:string; organization_name:string; organization_tracker_id:string; related_activity:string|null; related_activity_summary:{id:string;activity_type:string;occurred_at:string;notes:string}|null; subsequent_activities:{id:string;activity_type:string;occurred_at:string}[]; attached_emails:{id:string;subject:string;sender:string;occurred_at:string;uploaded_by:number|null}[]; author_name: string; contact: string | null; contact_name: string | null; participant_names:string[]; internal_attendee_names:string[]; next_steps:string; follow_up_items:import('./types').NextAction[]; direction:string; legacy_fields:Record<string,string>; attachments:{id:string;filename:string;size:number}[]; deliveries:{id:string;recipient_name:string;status:string;attempts:number;transport:string;can_retry:boolean}[]; activity_type: string; occurred_at: string; notes: string; created_at: string; request_id: string};
export type Page<T> = {count: number; next: string | null; previous: string | null; results: T[]};
let csrfToken = '';
function describeError(value: unknown, prefix=''): string {
  if (Array.isArray(value)) return value.map(v=>describeError(v,prefix)).join(' ');
  if (value && typeof value==='object') return Object.entries(value).map(([key,v])=>describeError(v,key==='detail'||key==='non_field_errors'?prefix:(prefix?prefix+'.'+key:key))).join(' ');
  return (prefix?prefix+': ':'')+String(value);
}
export class ApiError extends Error {
  constructor(public status: number, public fields: unknown) { super(describeError(fields)); }
}
export async function api<T>(path: string, method = 'GET', data?: unknown): Promise<T> {
  const response = await fetch(path, {method, credentials: 'same-origin', headers: {
    ...(!(data instanceof FormData) ? {'Content-Type': 'application/json'} : {}), ...(method !== 'GET' ? {'X-CSRFToken': csrfToken} : {}),
  }, ...(data !== undefined ? {body: data instanceof FormData ? data : JSON.stringify(data)} : {})});
  const body = await response.json().catch(() => ({detail: 'The request failed. Try again.'}));
  if (!response.ok) {
    if (response.status === 403 && path !== '/api/dev-login/') window.dispatchEvent(new Event('session-check'));
    throw new ApiError(response.status, body);
  }
  return body as T;
}
export async function loadSession() {
  const session = await api<Session>('/api/session/');
  csrfToken = session.csrfToken;
  return session;
}
