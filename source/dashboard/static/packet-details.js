(function(root){
 'use strict';
 function relayText(relay){if(!relay)return '';const names=(relay.candidates||[]).map(n=>n.name+' '+n.node_id);return 'Relay tag '+relay.tag+(names.length?' · possible: '+names.join(', '):' · identity unknown');}
 function requestLabel(job,seconds){
  const message=String(job?.message||'');
  if(/PKI_SEND_FAIL_PUBLIC_KEY/.test(message))return 'Public-key send failure · '+message;
  if(/RATE_LIMIT|rate.limit|cooldown/i.test(message))return 'Rate limited · '+message;
  const labels={waiting:'Awaiting data reply',acknowledged:'Delivery acknowledged · data reply not yet received',submitted:'Submitted · result unconfirmed',response:'Reply received',verified:'Verified by readback',timeout:'No reply before timeout',failed:'Radio reported failure',uncertain:'Send outcome unknown',rejected:'Request rejected'};
  return (labels[job?.status]||job?.status||'Unknown request state')+(Number.isFinite(seconds)&&seconds>0?' · '+Math.ceil(seconds)+' s left':'');
 }
 function append(container,details,document=root.document){
  if(!details)return;const el=(tag,text)=>{const e=document.createElement(tag);if(text!=null)e.textContent=String(text);return e;};
  const card=el('details'),title=el('summary','Packet details');card.className='packet-inspector';card.append(title);
  const grid=el('dl');
  const time=details.radio_time;let stamp=time;
  if(typeof time==='number')stamp=new Date(time*1000).toLocaleString();
  const rows={'Packet ID':details.packet_id,'Receiver':details.receiver,'Radio timestamp':stamp,'Observation':details.observation,'Transport':details.via_mqtt?'MQTT':details.transport,'Destination':details.destination,'Channel field':details.channel,'RSSI':details.rssi==null?null:details.rssi+' dBm','SNR':details.snr==null?null:details.snr+' dB','Hop start':details.hop_start,'Hop limit remaining':details.hop_limit,'Relay':relayText(details.relay)};
  for(const [label,value]of Object.entries(rows)){if(value==null||value==='')continue;grid.append(el('dt',label),el('dd',value));}
  card.append(grid);if(details.relay)card.append(el('p',details.relay.note));container.append(card);
 }
 const api={relayText,requestLabel,append};root.PacketDetails=api;if(typeof module==='object')module.exports=api;
})(globalThis);
