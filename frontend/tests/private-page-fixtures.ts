export const sub='11111111-1111-4111-8111-111111111111';
export const scope={stream_id:'22222222-2222-4222-8222-222222222222',asin:'B0GQTSHLLR',pin:'700001',baseline:'clair-pin-provider-receipt-v1'};
export const stamp=(sequence:number)=>new Date(Date.UTC(2026,9,25,0,sequence)).toISOString();
export const savedPoint=(sequence:number,amount:string|null='4299.000001')=>({observation_id:`33333333-3333-4333-8333-${String(sequence).padStart(12,'0')}`,sequence,
 availability:amount===null?'UNKNOWN' as const:'AVAILABLE' as const,price:amount===null?null:{amount,currency:'INR' as const},gap_reason:amount===null?'UNKNOWN' as const:null,
 check_started_at:stamp(sequence),check_completed_at:stamp(sequence),observed_at:amount===null?null:stamp(sequence)});
export const pricePage=(count=5000,start=count-99,end=count)=>({...scope,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,
 notice:'Private saved provider receipts; not continuous monitoring or independently verified source freshness.',
 items:Array.from({length:end-start+1},(_,i)=>savedPoint(start+i,start+i===count?null:undefined)),
 extrema:{lowest:{amount:'1.000001',currency:'INR'},highest:{amount:'9999.000001',currency:'INR'},observation_count:count,price_count:count-1},
 latest_point:savedPoint(count,null),last_successful_point:savedPoint(count-1),last_successful_price_point:savedPoint(count-1),
 snapshot_sequence:count,snapshot_expires_at:new Date(Date.now()+14*60*1000).toISOString(),next_cursor:start>1?'older_'+start:null,previous_cursor:end<count?'newer_'+end:null});
export const decisionPage=(start=4901,end=5000)=>({...scope,subscription_id:sub,source_origin:'NATIVE_HTTPS',automatic_monitoring:false,delivery_allowed:false,
 notice:'Private alert eligibility only; monitoring and external delivery remain disabled.',
 items:Array.from({length:end-start+1},(_,i)=>({id:`44444444-4444-4444-8444-${String(start+i).padStart(12,'0')}`,kind:'NO_ALERT',triggering_sequence:start+i,previous_sequence:null,target_price:null,created_at:stamp(start+i),origin:'NATIVE_HTTPS',delivery_allowed:false})),
 snapshot_sequence:5000,snapshot_expires_at:new Date(Date.now()+14*60*1000).toISOString(),next_cursor:start>1?'older_'+start:null,previous_cursor:end<5000?'newer_'+end:null});
