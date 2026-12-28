import {useEffect} from 'react';
import {ResourceState,useResource} from './ui';

// Opportunities were folded into organizations (Nov 2026). Old #opportunity links open the organization.
export function OpportunityRedirect({id}:{id:string}) {
  const record=useResource<{organization:string}>('/api/opportunities/'+id+'/');
  useEffect(()=>{if(record.data)window.location.replace('#organization/'+record.data.organization);},[record.data]);
  return <ResourceState resource={record}/>;
}
