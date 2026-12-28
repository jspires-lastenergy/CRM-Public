// Interface copy only. Never apply this to entered names, notes or email content.
const minorWords = new Set('a an and or nor but the at by for from in into of on onto to with without about above across after against along among around before behind below beneath beside between beyond during except inside near outside over past per since through throughout toward towards under underneath until upon via within'.split(' '));
const acronyms = new Set(['API','CRM','CSV','EML','ID','IDs','IPP','IT','KB','N/A','PDF','PKCE','PNG','JPEG','SMTP','TLS','TSV','UTC','XLS','XLSX']);
export function titleCase(value:string):string {
  let index=0;
  return value.replace(/[\p{L}\p{N}]+(?:[-’'][\p{L}\p{N}]+)*/gu,word=>{
    const lower=word.toLowerCase();
    const first=index++===0;
    if(acronyms.has(word))return word;
    const acronym=[...acronyms].find(a=>a.toUpperCase()===word.toUpperCase());
    if(acronym&&lower!=='it')return acronym;
    if(!first&&minorWords.has(lower))return lower;
    return word.split('-').map(part=>part.charAt(0).toUpperCase()+part.slice(1)).join('-');
  });
}

// Activity types, in the order people pick them.
export const CORRESPONDENCE_TYPES:[string,string][]=[['call','Call'],['email','Email'],['meeting','Meeting'],['text','Text Message'],['linkedin','LinkedIn Message'],['site_visit','Site Visit'],['conference','Conference'],['intro','Intro'],['prior_record','Prior Record'],['note','Note']];
export const typeName=(value:string)=>CORRESPONDENCE_TYPES.find(([key])=>key===value)?.[1]||titleCase(value);

// The Commercial Workbook's milestone ladder; the position is the Activity Log's "Ms #".
export const MILESTONES=['Sent','Reply','Meeting','NDA','Site Screen','Internal Referral','Press Release'];
export const MILESTONE_FLAGS:[string,number][]=[['Sent',1],['Reply',2],['Meeting',3],['NDA',4],['Site Screen',5]];
export const milestoneNumber=(value:string)=>{const i=MILESTONES.findIndex(m=>m.toLowerCase()===(value||'').trim().toLowerCase());return i<0?null:i+1;};
