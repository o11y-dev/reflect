/* Read prepared analysis only. Provider and agent actions require project settings. */
(function(){
  const field = id => document.getElementById('delivery-'+id);
  if (!field('panel')) return;
  if (isStaticDemo()) {
    document.getElementById('tab-button-delivery').hidden=true;
    return;
  }
  const source = id => '<a href="?tab=sessions&amp;range=all&amp;session='+encodeURIComponent(id)+'">Session '+escHtml(id.slice(-8))+'</a>';
  const taskRow = task => '<details><summary>'+escHtml(task.started.slice(0,16)+' · '+task.family+' · '+(task.segments[0]?.objective || 'No supported request'))+'</summary>'+
    task.segments.map(s=>'<p>'+escHtml([s.target,...s.constraints,...s.decisions,...s.corrections,...s.success_criteria].filter(Boolean).join(' · '))+'</p><small>'+escHtml(s.citations.join(', '))+'</small>').join('')+
    '<p>'+source(task.session)+' · Recorded outcome '+escHtml(task.outcome || 'unknown')+'</p></details>';
  let policy={}, offset=0, report={}, version=0;
  function render(){
    const query=field('filter').value.trim().toLowerCase();
    const rows=[...(report.changes||[]),...(report.commits||[])].filter(r=>JSON.stringify(r).toLowerCase().includes(query));
    field('results').innerHTML=report.updated ?
      (report.retained_from ? '<p>Showing the previous report. Provider access failed for '+escHtml(report.last_attempt.unavailable_hosts.join(', '))+'. Check background CLI authentication.</p>' : '')+
      '<p>'+escHtml(report.coverage?.targets ? report.coverage.synced+' repositories synced · '+report.coverage.failed+' failed' : report.repository || 'Local Git')+' · '+report.commits_total+' commits · '+(report.provider ? report.opened+' opened · '+report.merged+' merged':'Provider unavailable')+' · Since '+escHtml(report.since.slice(0,10))+' · Synced '+escHtml((report.retained_from || report.updated).slice(0,16))+'</p>'+
      rows.map(r=>{
        const links=(r.links||[]).map(l=>source(l.session)+' · '+escHtml([l.agent,l.role,l.basis,l.objective||''].join(' '))).join('<br>');
        const summary=r.sha ? r.sha.slice(0,12)+' · '+r.stamp.slice(0,10)+' · '+r.files+' files · +'+r.additions+' −'+r.deletions :
          (r.repository || '')+' #'+r.number+' · '+r.title+(r.authored?' · Authored':'')+(r.reviewed?' · Reviewed':'')+' · '+r.state+' · '+r.author;
        const info=r.sha ? r.sha : ['Review evidence '+(r.reviewers.join(', ')||'unavailable'),'Approvals '+(r.approvals.join(', ')||'none recorded'),'CI '+(r.checks.join(', ')||'unknown'),r.branch,r.merged?'Merged '+r.merged:'',
          r.commits.length+' commit references',r.calls ? r.tokens+' recorded tokens (input, cache, output)':'Usage unknown',
          r.priced_calls ? '$'+r.estimated_usd.toFixed(3)+' estimated ('+r.priced_calls+'/'+r.calls+' calls priced)':'Cost unknown',r.url].join(' · ');
        return '<details><summary>'+escHtml(summary)+(links?' · Agent linked':'')+'</summary><p>'+escHtml(info)+'</p>'+(links||'No captured link')+(r.hints||[]).map(h=>'<p>'+source(h.session)+' · '+escHtml(h.confidence)+' '+(h.basis==='patch'?'patch':'branch')+' match, no cost assigned</p>').join('')+'</details>';
      }).join('') : 'No saved report. Enter a checkout root and sync delivery.';
    document.querySelector('[data-enrich="prev"]').disabled=offset===0;
    document.querySelector('[data-enrich="next"]').disabled=offset+100>=Math.max(report.changes_total||0,report.commits_total||0);
  }
  async function load(){
    const seq=++version, root=field('root').value.trim();
    const query='?project_root='+encodeURIComponent(root);
    const [data,intent]=await Promise.all(['delivery'+query+'&offset='+offset,'intent'+query].map(path=>ledgerRequest('/api/enrichment/'+path)));
    if(seq!==version || root!==field('root').value.trim()) return;
    report=data;
    render();
    field('projects').innerHTML=intent.projects.map(p=>'<option value="'+escHtml(p.project_root)+'"></option>').join('');
    const p=intent.projects.find(p=>p.project_root===root)||{};
    field('agent').value=p.agent||'';
    field('model').value=p.model||'';
    field('native').checked=!!p.native;
    field('provider').value=p.provider||'';
    field('repo').value=p.repository||'';
    field('budget').value=p.daily_budget??20;
    policy=p;
    const failures=(intent.attempts||[]).filter(a=>a.status!=='complete').length;
    field('tasks').innerHTML='<p>'+escHtml(intent.stop_utc ? (intent.paused?'Paused':'Pilot ends '+intent.stop_utc+' UTC')+' · '+(intent.independent_sessions||0)+' independent sessions · ' : '')+intent.calls_today+' calls today · '+failures+' failed or reserved · '+(intent.classified||0)+' classified · '+(intent.pending||0)+' pending in latest run</p>'+intent.tasks.map(taskRow).join('');
  }
  const fail=e=>{field('status').textContent=e.message;};
  field('filter').oninput=render;
  field('root').onchange=()=>{offset=0; load().catch(fail);};
  document.getElementById('tab-delivery').addEventListener('click',async e=>{
    const action=e.target.dataset.enrich;
    if(!action)return;
    const project_root=field('root').value.trim();
    if(!project_root){field('status').textContent='Enter a project folder.';return;}
    field('preview').textContent='';
    field('status').textContent='Loading…';
    try{
      if(action==='configure'){
        await ledgerRequest('/api/enrichment/project',{method:'PUT',body:{...(policy.project_root===project_root?policy:{}),project_root,agent:field('agent').value||null,
          model:field('model').value,native:field('native').checked,daily_budget:Number(field('budget').value),
          provider:field('provider').value||null,repository:field('repo').value}});
      }else if(['sync','analyze','preview'].includes(action)){
        let job=await ledgerRequest('/api/enrichment/'+action,{method:'POST',body:{project_root,period:field('period').value}});
        if(action==='preview') field('preview').textContent=JSON.stringify(job,null,2);
        while(['queued','running'].includes(job.state)){
          field('status').textContent=job.progress?.stage||job.state;
          await new Promise(resolve=>setTimeout(resolve,1500));
          job=await ledgerRequest(job.status_url);
        }
        if(job.state && job.state!=='succeeded') throw new Error(job.error||job.state);
      }
      offset=action==='prev'?Math.max(0,offset-100):action==='next'?offset+100:0;
      try{localStorage.setItem('reflect.delivery.root',project_root);}catch{}
      await load();
      field('status').textContent='Ready';
    }catch(error){fail(error);}
  });
  try{field('root').value=localStorage.getItem('reflect.delivery.root')||'';}catch{}
  document.addEventListener('dashboard-route-changed',async e=>{
    const tab=e.detail.tab;
    if(tab==='delivery'){load().catch(fail);return;}
    const panel=document.getElementById('inferred-'+tab);
    if(!panel)return;
    panel.hidden=true;
    let root=field('root').value.trim();
    const sid=currentParams().get('session');
    if(!root && ['sessions','workflows','impact','inbox'].includes(tab)){
      try{
        const active=(await ledgerRequest('/api/enrichment/intent')).projects.filter(p=>p.agent);
        if(active.length===1 && !field('root').value) field('root').value=root=active[0].project_root;
      }catch{return;}
    }
    if(!root || (tab==='sessions'&&!sid))return;
    try{
      const result=await ledgerRequest('/api/enrichment/'+(tab==='sessions'?'intent':'inferred')+'?project_root='+encodeURIComponent(root)+(sid?'&session='+encodeURIComponent(sid):''));
      if(result.stale){
        panel.textContent='Inferred comparisons use an older report. Run analysis in Delivery to recheck evidence.';
        panel.hidden=false;
        return;
      }
      const rows=tab==='sessions'?result.tasks.map(taskRow):tab==='impact'?(result.comparisons||[]).map(c=>'<p>'+escHtml(c.family+' · '+c.metric+' · '+c.state+' · '+[c.before,c.after].map(v=>(v.mean??'Unavailable')+' ('+v.measured+'/'+v.selected+')').join(' → '))+'</p>'):
        (result.opportunities||[]).map(o=>'<details><summary>Draft opportunity · '+escHtml(o.family)+' · '+o.checked+' independently checked sessions</summary><p>'+escHtml(o.proposal)+'</p>'+o.sessions.map(source).join(' · ')+'</details>');
      if(tab==='workflows' && result.patterns?.length) rows.push('<h4>Observed patterns · unverified</h4>',...result.patterns.map(p=>'<p>'+escHtml(p.family+' · '+p.steps.join(' → ')+' · '+p.breadth+' independent sessions')+'<br>'+p.sessions.map(source).join(' · ')+'</p>'));
      if(tab==='inbox') for(const c of result.coaching||[]) rows.push('<p>Draft opportunity · '+escHtml(c.dimension)+' · '+escHtml(c.summary)+' '+(c.session?source(c.session):'')+'</p>');
      panel.innerHTML='<h3 class="product-section-title">Inferred · '+escHtml(root)+'</h3>'+rows.join('');
      if(tab==='inbox' && rows.length) panel.insertAdjacentHTML('beforeend','<small>Sample of '+Number(result.sample)+' classified tasks. Benefits unmeasured.</small>');
      panel.hidden=!rows.length;
    }catch{panel.hidden=true;}
  });
})();
