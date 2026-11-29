const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('source/dashboard/static/overview-focus.js','utf8');
const script=source.slice(source.indexOf('    let restoreQueued='),source.indexOf('    new MutationObserver(()=>{buildLinks();restore();}'));
function harness(){
 const frames=[],visits=[],available=new Set(['overview']);
 const context={restoring:true,intendedPage:'comparison',document:{readyState:'loading'},requestAnimationFrame:callback=>frames.push(callback),visit:(id,mode)=>{visits.push([id,mode]);return available.has(id);}};
 vm.createContext(context);vm.runInContext(script,context);
 return {context,frames,visits,available,flush(){frames.splice(0).forEach(fn=>fn());}};
}
const delayed=harness();delayed.context.restore();delayed.flush();
assert.equal(delayed.context.restoring,true,'known async pages must wait for registration');
assert.deepEqual(delayed.visits,[['comparison','replace']]);
delayed.available.add('comparison');delayed.context.restore();delayed.flush();
assert.equal(delayed.context.restoring,false);assert.equal(delayed.visits.at(-1)[0],'comparison');
const unknown=harness();unknown.context.intendedPage='missing';vm.runInContext('navigationReady=true',unknown.context);
unknown.context.restore();unknown.flush();assert.equal(unknown.context.restoring,false);assert.equal(unknown.visits.at(-1)[0],'overview');
console.log('PASS: delayed page registration preserves restored selection; unknown pages fall back after loading completes');
