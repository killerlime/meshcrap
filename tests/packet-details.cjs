const assert=require('node:assert/strict');
const p=require('../source/dashboard/static/packet-details.js');
assert.match(p.relayText({tag:'0x47',candidates:[{name:'Candidate',node_id:'!12345647'}]}),/possible/);
assert.match(p.requestLabel({status:'waiting'},19),/19 s left/);
assert.match(p.requestLabel({status:'acknowledged'}),/data reply not yet received/);
assert.match(p.requestLabel({status:'failed',message:'Radio reported: PKI_SEND_FAIL_PUBLIC_KEY'}),/Public-key send failure/);
assert.match(p.requestLabel({status:'failed',message:'RATE_LIMIT_EXCEEDED'}),/Rate limited/);
assert.match(p.requestLabel({status:'timeout'}),/No reply/);
console.log('Packet inspection and request-state presentation checks passed');
