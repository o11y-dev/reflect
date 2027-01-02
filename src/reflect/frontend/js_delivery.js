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
  let frozen=null;
  function citation(session,s,root){
    const id=s.session||session, ref=s.ref||'';
    if(ref.startsWith('history:') && s.history_session && root){
      const [,revision,ordinal]=ref.split(':');
      const link=new URLSearchParams({tab:'sessions',history_workspace:root,
        history_session:s.history_session,history_revision:revision,history_ordinal:ordinal});
      return '<a href="?'+escHtml(link.toString())+'">History message '+escHtml(ordinal)+'</a>';
    }
    if(!ref||ref.startsWith('native:')||ref.startsWith('history:')) return source(id);
    return '<a href="?tab=sessions&amp;range=all&amp;session='+encodeURIComponent(id)+
      '&amp;evidence='+encodeURIComponent(ref)+'">'+escHtml(ref)+'</a>';
  }
  function evidence(card,root){
    const scope=[card.goal,card.artifact,card.constraint].filter(Boolean).join(' · ');
    const exceptions=(card.exceptions||[]).map(escHtml).join(' · ');
    return '<article class="ledger-card"><h4>'+escHtml(card.check)+'</h4>'+
      '<p>When working on '+escHtml(scope)+' · '+escHtml(card.decision)+'</p>'+
      (exceptions?'<p>Check for exceptions · '+exceptions+'</p>':'')+
      '<p>'+Number(card.corrections)+' explicit corrections in '+Number(card.roots)+' independent conversations · '+
      Number(card.counterexamples??(card.roots-card.corrections))+' without an explicit reversal. Verify against current requirements.</p>'+
      '<details><summary>View evidence</summary>'+card.evidence.map(row=>'<p>'+source(row.session)+' · '+escHtml(row.unit)+' · '+escHtml(row.rationale)+
      ' · '+escHtml(row.selected||'')+(row.alternative?' → '+escHtml(row.alternative):' · No explicit correction')+'</p>'+
      Object.entries(row.sources).map(([name,s])=>'<p><strong>'+escHtml(name)+'</strong> '+escHtml(s.text)+
      ' '+citation(row.session,s,root)+'</p>').join('')).join('')+
      (card.omitted?'<p>'+Number(card.omitted)+' more roots omitted</p>':'')+'</details></article>';
  }
  function exclusions(c){
    return [['Procedure evidence',c.procedure_exclusions],['Excluded executions',c.execution_exclusions],
      ['Groups without a suggestion',c.group_exclusions]].map(([label,counts])=>{
        const entries=Object.entries(counts||{}).map(([k,n])=>Number(n)+' '+escHtml(k.replaceAll('_',' ')));
        return entries.length?'<p>'+label+' · '+entries.join(' · ')+'</p>':'';
      }).join('');
  }
  function previewResult(job){
    const c=job.coverage||{};
    const panel=field('preview');
    panel.innerHTML='<strong>'+escHtml(job.reason||(job.paused?'Pilot paused.':'Ready for input review.'))+'</strong>'+
      '<p>'+Number(c.eligible_roots||0)+' eligible conversations · '+Number(c.overlap||0)+' overlapping conversations excluded · No model calls</p>'+
      (c.max_procedure_roots!==undefined?'<p>Largest shared procedure · '+Number(c.max_procedure_roots)+' of 8 discovery conversations</p>':'')+exclusions(c);
    if(job.packet){
      const packet=document.createElement('pre');
      packet.style.whiteSpace='pre-wrap';
      packet.textContent=JSON.stringify({agent:job.agent,model:job.model,instructions:job.instructions,omissions:job.omissions,packet:job.packet},null,2);
      panel.append(packet);
    }
  }
  function coverageLine(c){
    const counts=['accepted','rejected','unresolved'].map(k=>Number(c[k]||0)+' '+k).join(' · ');
    const reasons=Object.entries(c.rejection_reasons||{}).map(([k,n])=>Number(n)+' '+escHtml(k.replaceAll('_',' ')));
    const gaps=['excluded','truncated','stale_sources','withheld_groups','pending','omitted_cards','failed_starts_today','reserved_today']
      .filter(k=>c[k]).map(k=>Number(c[k])+' '+k.replaceAll('_',' '));
    return '<p><small>'+Number(c.examined||0)+' '+(c.examined_unit==='conversations'?'conversations':'executions')+' examined · '+
      Number(c.proposed||0)+' proposals · '+counts+' · '+Number(c.published||0)+' checks shown · '+Number(c.omitted||0)+' evidence rows omitted</small></p>'+
      (reasons.length?'<p>Rejected proposals · '+reasons.join(' · ')+'</p>':'')+
      exclusions(c)+(gaps.length?'<p>Coverage limits · '+gaps.join(' · ')+'</p>':'');
  }
  function inbox(result){
    const cards=result.decision_suggestions||[], coverage=result.decision_coverage||{};
    const notes={
      no_recurrence:'No recurring decision was found in the examined tasks.',
      insufficient:'Insufficient evidence for a check. A decision needs three independent conversations and two explicit corrections.',
      missing_coverage:'Analysis coverage is incomplete. Check the project and Intent settings in Delivery.',
      failed:'Analysis failed or was interrupted. Review attempts in Delivery before planning another run.',
      partial:'Partial coverage. These checks use only the supported evidence.',
      dismissed:'All current suggestions were dismissed.'
    };
    const note=coverage.validator_outdated?'Run local analysis in Delivery to recheck earlier evidence.':notes[coverage.status]||(!cards.length?'No recurring decision has enough visible evidence.':'');
    return '<h4>Recurring decisions</h4>'+(note?'<p>'+escHtml(note)+'</p>':'')+coverageLine(coverage)+
      cards.map((card,i)=>'<div>'+evidence(card)+
      '<button class="ledger-button" data-vote="useful" data-card="'+i+'" '+(card.useful?'disabled':'')+'>'+(card.useful?'Marked useful':'Useful')+'</button> '+
      '<button class="ledger-button" data-vote="dismiss" data-card="'+i+'">Dismiss</button></div>').join('');
  }
  async function review(project_root,stage,answers){
    const data=await ledgerRequest('/api/enrichment/review',{method:'POST',body:{project_root,stage,answers}});
    if(project_root!==field('root').value.trim())return;
    const panel=field('review');
    const ask={unaided:'Record initial checks and constraints before viewing suggestions.',assisted:'Verify each pattern. Record additional checks or why it does not apply.',compare:'Compare with later turns. Record actual corrections, valid alternatives, misses, false alarms and abstentions.'};
    panel.innerHTML='<h4>'+escHtml(ask[data.stage]||data.stage||'Preview the pilot first')+'</h4>';
    if(data.stage==='inconclusive'){
      panel.textContent=data.reason;
      return;
    }
    if(data.abstained){
      panel.innerHTML='<h4>No supported check. Review closed.</h4>'+coverageLine(data.decision_coverage)+
        '<p>No answers required. The comparison remains inconclusive.</p>';
      return;
    }
    if(!data.validation){
      if(['failed','interrupted','reserved'].includes(data.stage))panel.insertAdjacentHTML('beforeend','<p>One launch reserved. No retry. '+escHtml(JSON.stringify(data))+'</p>');
      return;
    }
    if(data.decision_suggestions)panel.insertAdjacentHTML('beforeend',coverageLine(data.decision_coverage)+(data.decision_suggestions.map(card=>evidence(card,project_root)).join('')||'<p>Discovery abstained.</p>'));
    if(data.recheck)panel.insertAdjacentHTML('beforeend','<h4>Local recheck · original result preserved</h4>'+
      coverageLine(data.recheck.decision_coverage)+data.recheck.decision_suggestions.map(card=>evidence(card,project_root)).join(''));
    data.validation.forEach((events,i)=>{
      const text=document.createElement('p');
      text.textContent=(i+1)+'. '+events.map(e=>e.slice(1).join(' · ')).join(' / ')+
        ['unaided','assisted','compare'].map(k=>data[k]?' · '+k+' · '+data[k][i]:'').join('');
      panel.append(text);
      if(ask[data.stage]){
        const input=document.createElement('textarea');
        input.setAttribute('aria-label','Review answer '+(i+1));
        panel.append(input);
      }
    });
    const info=document.createElement('p');
    info.textContent=JSON.stringify({omissions:data.omissions,coverage:data.decision_coverage,usage:data.usage,estimated_usd:data.estimated_usd??'unknown',preparation_seconds:data.preparation_seconds,analysis_seconds:data.analysis_seconds,review_seconds:data.review_seconds});
    panel.append(info);
    if(ask[data.stage]){
      const lock=document.createElement('button');
      lock.className='ledger-button';
      lock.textContent='Lock all four answers';
      lock.onclick=()=>review(project_root,data.stage,Array.from(panel.querySelectorAll('textarea'),i=>i.value)).catch(fail);
      panel.append(lock);
    }
  }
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
  function resetPreview(){frozen=null;field('preview').textContent='';field('review').textContent='';}
  field('pilot').onchange=()=>{field('family').disabled=!field('pilot').checked;resetPreview();};
  field('family').onchange=field('period').onchange=resetPreview;
  field('root').oninput=resetPreview;
  field('root').onchange=()=>{offset=0; load().catch(fail);};
  document.getElementById('tab-delivery').addEventListener('click',async e=>{
    const action=e.target.dataset.enrich;
    if(!action)return;
    const project_root=field('root').value.trim();
    if(!project_root){field('status').textContent='Enter a project folder.';return;}
    if(action==='configure'||action==='preview')resetPreview();
    field('status').textContent='Loading…';
    try{
      if(action==='review'){
        await review(project_root);
      }else if(action==='configure'){
        await ledgerRequest('/api/enrichment/project',{method:'PUT',body:{...(policy.project_root===project_root?policy:{}),project_root,agent:field('agent').value||null,
          model:field('model').value,native:field('native').checked,daily_budget:Number(field('budget').value),
          provider:field('provider').value||null,repository:field('repo').value}});
      }else if(['sync','analyze','preview'].includes(action)){
        const pilot=field('pilot').checked && action!=='sync';
        if(pilot && action==='analyze' && (!frozen || frozen.paused || frozen.root!==project_root || !frozen.preview_id))throw new Error('Preview an enabled pilot first.');
        const family=pilot&&action==='preview'?field('family').value||undefined:undefined;
        let job=await ledgerRequest('/api/enrichment/'+action,{method:'POST',body:{project_root,period:field('period').value,pilot,family,preview_id:pilot&&action==='analyze'?frozen.preview_id:undefined}});
        if(pilot && action==='preview' && project_root===field('root').value.trim())frozen={...job,root:project_root};
        if(project_root!==field('root').value.trim())return;
        if(action==='preview'){
          if(pilot)previewResult(job);
          else field('preview').textContent=JSON.stringify(job,null,2);
        }
        while(['queued','running'].includes(job.state)){
          field('status').textContent=job.progress?.stage||job.state;
          await new Promise(resolve=>setTimeout(resolve,1500));
          job=await ledgerRequest(job.status_url);
        }
        if(pilot && action==='analyze' && job.state==='succeeded'){frozen=null;await review(project_root);}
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
      if(field('root').value.trim()!==root)return;
      if(result.stale){
        panel.textContent='Inferred comparisons use an older report. Run analysis in Delivery to recheck evidence.';
        panel.hidden=false;
        return;
      }
      const rows=tab==='sessions'?result.tasks.map(taskRow):tab==='impact'?(result.comparisons||[]).map(c=>'<p>'+escHtml(c.family+' · '+c.metric+' · '+c.state+' · '+[c.before,c.after].map(v=>(v.mean??'Unavailable')+' ('+v.measured+'/'+v.selected+')').join(' → '))+'</p>'):
        (result.opportunities||[]).map(o=>'<details><summary>Draft opportunity · '+escHtml(o.family)+' · '+o.checked+' independently checked sessions</summary><p>'+escHtml(o.proposal)+'</p>'+o.sessions.map(source).join(' · ')+'</details>');
      if(tab==='workflows' && result.patterns?.length) rows.push('<h4>Observed patterns · unverified</h4>',...result.patterns.map(p=>'<p>'+escHtml(p.family+' · '+p.steps.join(' → ')+' · '+p.breadth+' independent sessions')+'<br>'+p.sessions.map(source).join(' · ')+'</p>'));
      if(tab==='inbox'){
        rows.push('<section data-decisions>'+inbox(result)+'</section>');
        panel.onclick=async event=>{
          const button=event.target.closest('[data-vote]');
          if(!button||field('root').value.trim()!==root)return;
          const card=result.decision_suggestions[Number(button.dataset.card)];
          try{
            await ledgerRequest('/api/enrichment/feedback',{method:'POST',body:{project_root:root,id:card.id,revision:card.revision,action:button.dataset.vote}});
            if(button.dataset.vote==='dismiss'){
              result.decision_suggestions=result.decision_suggestions.filter(c=>c!==card);
              result.decision_coverage.published=result.decision_suggestions.length;
              if(!result.decision_suggestions.length)result.decision_coverage.status='dismissed';
              const section=button.closest('[data-decisions]');
              if(section?.isConnected)section.innerHTML=inbox(result);
            }
            else {card.useful=true;button.disabled=true;button.textContent='Marked useful';}
          }catch{button.textContent='Refresh Inbox';}
        };
      }
      if(tab==='inbox') for(const c of result.coaching||[]) rows.push('<p>Draft opportunity · '+escHtml(c.dimension)+' · '+escHtml(c.summary)+' '+(c.session?source(c.session):'')+'</p>');
      panel.innerHTML='<h3 class="product-section-title">Inferred · '+escHtml(root)+'</h3>'+rows.join('');
      if(tab==='inbox' && rows.length) panel.insertAdjacentHTML('beforeend','<small>Sample of '+Number(result.sample||0)+' classified tasks. Benefits unmeasured.</small>');
      panel.hidden=!rows.length;
    }catch{panel.hidden=true;}
  });
})();
