(() => {
  'use strict'
  const $ = (q, root=document) => root.querySelector(q)
  const all = (q, root=document) => [...root.querySelectorAll(q)]
  const {steps, films, pdf:installBook, manualPdf:productBook, clips} = JSON.parse($('#guide').textContent)
  const bookName = name => typeof name==='string' && /^[\w -]+\.pdf$/i.test(name) ? name : ''
  const pdf=bookName(installBook), manualPdf=bookName(productBook)
  const html = document.documentElement
  function element(tag, ...children) {
    const node=document.createElement(tag)
    node.append(...children)
    return node
  }
  function icon(name) {
    const ns='http://www.w3.org/2000/svg'
    const svg=document.createElementNS(ns,'svg')
    svg.classList.add('icon')
    svg.setAttribute('aria-hidden','true')
    const use=document.createElementNS(ns,'use')
    use.setAttribute('href','#ic-'+name)
    svg.append(use)
    return svg
  }
  const clock = t => Math.floor(t/60) + ':' + String(Math.floor(t%60)).padStart(2,'0')
  const reader = all('#instructions article'), topics=all('#reference article')
  const video = $('#player'), pause = $('#pause'), speed = $('#speed'), cc = $('#cc')
  const find = $('#find'), query = $('#query'), results = $('.results')
  const viewer = $('#viewer'), pan = $('#pan'), zoomed = $('#pan img')
  const library = $('#library'), cache = {}
  let current = -1, film = '', loaded = '', pending = null, held = false, inSeek = false, raf = 0
  let captions = false, rate = 1, pick = -1, returnPoint = null
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual'
  const indexOf = id => steps.findIndex(s=>s.id===id || s.group===id)
  function timeFor(index, key='full') {
    const s = steps[index]
    return s && films[key]?.times[s.scene]
  }
  const first = key => steps.findIndex((_,i)=>timeFor(i,key)!==undefined)
  function compatible(index,key) {
    return key && timeFor(index,key)===undefined ? 'full' : key
  }
  const hash = (i,key,scene='') => '#' + [key,steps[i].id,scene].filter(Boolean).map(encodeURIComponent).join('/')
  const linkTo = i => hash(i,compatible(i,film))
  const brand='The Other Dude V10'
  const speak = value => $('#announce').textContent=value
  const block = () => reader[current]
  const heading = () => $('h1',block())
  let page='home', currentTopic='', stepImages=[], slide=0, stepOnly=false
  const article = code => topics.find(t=>t.dataset.ref===code)
  const instructions=$('#instructions')
  const exampleCopy={
    overview:['Six devices are offline at Harbor Point.','View incident'],
    incident:['All six share Harbor Gateway.','View alerts']
  }
  function sample(key){
    for (const b of all('[data-view]')) b.setAttribute('aria-pressed',String(b.dataset.view===key))
    for (const b of all('[data-screen]')) b.hidden=b.dataset.screen!==key
    $('.sample-answer p').textContent=exampleCopy[key][0]
    $('#switch-example').firstChild.nodeValue=exampleCopy[key][1]+' '
    $('.sample-stage').classList.add('changing')
  }
  for(const b of all('[data-view]')) b.onclick=()=>sample(b.dataset.view)
  $('#switch-example').onclick=()=>sample($('[data-screen="incident"]').hidden?'incident':'overview')
  $('#menu').onclick=()=>{video.pause();$('#navigation').showModal()}
  const tours=clips.filter(([key])=>Number.isFinite(films.full.times[key]))
  if(tours.length){
    const tour=document.createElement('section')
    tour.className='tour'
    tour.setAttribute('aria-label','Product tour')
    tour.append(element('h2','In the video'))
    for(const [key,title] of tours){
      const time=element('span',icon('play'),clock(films.full.times[key]))
      const link=element('a',time,title)
      link.className='play'
      link.href=hash(0,'full',key)
      tour.append(link)
    }
    $('.prose',reader[0]).append(tour)
  }
  const guideStart=steps[0].id
  function documentHash(value){
    const parts=value.slice(1).split('/')
    const key=parts.length>1 && ['full','router'].includes(parts[0]) ? parts[0] : ''
    const id=parts[key ? 1 : 0]
    if(!key && ['pricing','help'].includes(id))return {i:-1,id:'manual',topic:id==='pricing'?'licensing':'support'}
    const i=indexOf(id==='install'?guideStart:id)
    const scene=i===0 && key==='full' && tours.some(([s])=>s===parts[2]) ? parts[2] : ''
    return {i,key,scene,id,topic:!key&&id==='manual'?parts[1]:''}
  }
  function setHash(suffix,replace=false) {
    if(!suffix.startsWith('#') || suffix===location.hash)return
    try {history[replace?'replaceState':'pushState'](null,'',suffix)}
    catch {location.hash=suffix}
  }
  function address(key='',replace=false,scene=''){
    setHash(hash(current,key,scene),replace)
  }
  function selectNav(name){
    for(const a of all('.places a')){
      if(a.dataset.place===name)a.setAttribute('aria-current','page')
      else a.removeAttribute('aria-current')
    }
  }
  function setPage(next,selected=next) {
    if(next!=='manual')topics.forEach(t=>t.classList.remove('current'))
    if(next!=='guide')reader.forEach(t=>t.classList.remove('current'))
    page=next
    html.dataset.page=page
    selectNav(selected)
    CSS.highlights?.delete('guide-match')
  }
  function shelf(value){
    for(const b of all('[data-shelf]'))b.setAttribute('aria-pressed',String(b.dataset.shelf===value))
    for(const section of all('[data-shelf-id]'))section.hidden=section.dataset.shelfId!==value
  }
  for(const b of all('[data-shelf]'))b.onclick=()=>{
    shelf(b.dataset.shelf)
    const chooser=b.closest('.chooser')
    if(phone.matches && chooser.getBoundingClientRect().bottom>innerHeight-250)
      chooser.scrollIntoView({block:'start'})
  }
  shelf($('[data-shelf]').dataset.shelf)

  const phone=matchMedia('(max-width:720px)')
  const detailButton=$('#topic-details')
  function detailState(){
    const art=article(currentTopic)
    const details=art ? all('details',art) : []
    detailButton.hidden=!phone.matches || details.length<2
    if(detailButton.hidden)return
    const expanded=details.every(d=>d.open)
    detailButton.setAttribute('aria-controls',art.id)
    detailButton.setAttribute('aria-expanded',String(expanded))
    detailButton.textContent=expanded?'Collapse all':'Show all'
  }
  detailButton.onclick=()=>{
    const open=detailButton.getAttribute('aria-expanded')!=='true'
    for(const d of all('details',article(currentTopic)))d.open=open
    detailState()
  }
  $('#reference').addEventListener('toggle',event=>{
    if(event.target.closest('article.current'))detailState()
  },true)
  // Apply phone defaults only once so returning to a topic respects the reader's choices.
  let phoneStarted=false
  function readerLayout(){
    if(phone.matches && !phoneStarted){
      for(const d of all('details[data-phone]'))d.open=true
      phoneStarted=true
    }
    detailState()
  }
  readerLayout()
  phone.addEventListener('change',readerLayout)
  function showDocument(id,topic='',push=true,focus=true){
    video.pause()
    pending=null
    clearHold()
    film=''
    const art=article(topic)
    currentTopic=art?.dataset.ref||''
    const directory=id==='manual'
    const fragment=art?'#manual/'+encodeURIComponent(topic):directory?'#manual':'#home'
    if(push)setHash(fragment)
    if(art){
      setPage('manual')
      shelf(art.dataset.place)
      detailState()
      topics.forEach(t=>t.classList.toggle('current',t===art))
      const title=$('h1',art)
      document.title=title.textContent+' · '+brand
      for(const link of all('.catalog details a')){
        if(link.hash===fragment){
          link.setAttribute('aria-current','page')
          link.closest('.catalog > details').open=true
          link.closest('details').open=true
          const catalog=$('.catalog')
          catalog.scrollTop=0
          const y=link.getBoundingClientRect(), c=catalog.getBoundingClientRect()
          if(y.bottom>c.bottom-6||y.top<c.top+6)catalog.scrollTop+=y.top-c.top-c.height*.65
        }else link.removeAttribute('aria-current')
      }
      window.scrollTo(0,0)
      if(focus)title.focus({preventScroll:true})
    }else{
      setPage('home',directory?'manual':'home')
      document.title=brand+(directory?' · Manual':' · Network monitoring')
      const last=directory && !push && phone.matches && article(history.state?.manualLink)
      if(last){
        shelf(last.dataset.place)
        const link=$('.groups a[href="#manual/'+last.dataset.ref+'"]')
        link.scrollIntoView({block:'center'})
        link.focus({preventScroll:true})
        return
      }
      if(directory)$('#manual').scrollIntoView({block:'start'})
      else window.scrollTo(0,0)
      if(focus)$(directory?'#index-title':'#home h1').focus({preventScroll:true})
    }
  }
  function showSlide(n) {
    if (n<0||n>=stepImages.length)return
    slide=n
    const src=stepImages[n],img=$('#picture img')
    img.src=src.src
    img.alt=src.alt
    $('#picture').setAttribute('aria-label','Enlarge screenshot. '+src.alt)
    $('#shot-caption').textContent=src.closest('figure').querySelector('figcaption').textContent
    $('#shot-caption').scrollTop=0
    $('#slides').hidden=stepImages.length<2
    $('#shot-count').textContent=(n+1)+' / '+stepImages.length
    $('#shot-prev').disabled=!n
    $('#shot-next').disabled=n===stepImages.length-1
  }
  $('#shot-prev').onclick=()=>showSlide(slide-1)
  $('#shot-next').onclick=()=>showSlide(slide+1)
  function syncPage(i,key){
    const moved=current!==i || page!=='guide'
    if (moved || key) returnPoint=null
    if(!moved && key===film) return
    setPage('guide')
    current=i
    film=key
    const s=steps[i]
    document.title=s.title+' · '+brand
    reader.forEach((node,n)=>node.classList.toggle('current',n===i))
    if(moved){
      stepImages=all('.figures img',block())
      showSlide(0)
      instructions.scrollTop=0
    }
    for(const a of all('[data-chapter]')){
      if(a.dataset.chapter===s.group)a.setAttribute('aria-current','step')
      else a.removeAttribute('aria-current')
      a.href=linkTo(indexOf(a.dataset.chapter))
    }
    $('#meter').style.setProperty('--progress',((i+1)*100/steps.length)+'%')
    $('#chapter-name').textContent=s.chapter
    $('#jump span').textContent='Step '+(i+1)+' of '+steps.length
    $('#jump').title=s.chapter+' · All steps'
    $('#jump').setAttribute('aria-label','Step '+(i+1)+' of '+steps.length+'. Show all steps.')
    const prev=$('#prev'),next=$('#next'),last=i===steps.length-1
    prev.setAttribute('aria-disabled',String(!i))
    if(i)prev.href=linkTo(i-1)
    else prev.removeAttribute('href')
    prev.title=i?'Previous step · '+steps[i-1].title:'First step'
    next.href=last?'#manual':linkTo(i+1)
    next.title=last?'Open the manual':'Next step · '+steps[i+1].title
    $('span',next).textContent=last?'Done':'Next'
    $('#show-shot').setAttribute('aria-pressed',String(!key))
    $('#watch').setAttribute('aria-pressed',String(!!key))
    const label=key?(key==='router'?'RouterOS':'Video'):returnPoint?
      ((returnPoint.advance?'Continue':'Resume')+' '+clock(returnPoint.at)):'Watch '+clock(i===0?films.full.duration:timeFor(i))
    $('#watch span').textContent=label
    $('#watch').title=returnPoint?'Continue at '+clock(returnPoint.at):'Watch this step from '+clock(timeFor(i))
    $('#zoom').hidden=$('#picture').hidden=$('.picture-tools').hidden=!!key
    $('#replay').hidden=$('#theater').hidden=$('.video-tools').hidden=!key
    speak('Step '+(i+1)+' of '+steps.length+'. '+s.title)
  }
  // Embedded movies are decoded once, on first use, in bounded chunks. Keep the blob for seeks and downloads.
  // The web edition keeps files in media/. The standalone reader embeds
  // images and captions, and creates object URLs for larger downloads.
  function mediaFile(value, ext) {
    if(typeof value!=='string' || !value.startsWith('media/') || !value.endsWith(ext))return null
    const name=value.slice(6,-ext.length)
    return /^[\w-]+$/.test(name)?'media/'+encodeURIComponent(name)+ext:null
  }
  function embedded(value, prefix) {
    if(typeof value!=='string' || !value.startsWith(prefix))return null
    const data=value.slice(prefix.length)
    return data.length%4===0 && /^[A-Za-z0-9+/]+={0,2}$/.test(data)?prefix+data:null
  }
  function poster(film) {
    return film.src?mediaFile(film.poster,'.jpg'):embedded(film.poster,'data:image/jpeg;base64,')
  }
  function source(key) {
    if (films[key]?.src) return mediaFile(films[key].src,'.mp4')
    if (cache[key]) return cache[key]
    const tag = $('#payload-'+key)
    if (!tag) return null
    const bytes = [], data = tag.textContent, size = 256*1024
    for(let i=0; i<data.length; i+=size) {
      const part=data.slice(i,i+size)
      if (Uint8Array.fromBase64) bytes.push(Uint8Array.fromBase64(part))
      else {
        const chunk = atob(part), a = new Uint8Array(chunk.length)
        for(let j=0;j<a.length;j++) a[j]=chunk.charCodeAt(j)
        bytes.push(a)
      }
    }
    cache[key]=URL.createObjectURL(new Blob(bytes,{type:!films[key]?'application/pdf':'video/mp4'}))
    tag.remove()
    return cache[key]
  }
  function start() {
    video.play().catch(err=>{
      if(err.name==='NotAllowedError') speak('Use Play in the video to begin.')
      else if(err.name!=='AbortError') $('#fault').hidden=false
    })
  }
  function setCaptionState() {
    const on = video.textTracks[0]?.mode==='showing'
    captions=on
    cc.setAttribute('aria-pressed',String(on))
    cc.title=on?'Hide captions':'Show captions'
  }
  function seekPending() {
    if (video.readyState < 1 || pending===null) return
    const target=pending
    pending=null
    video.currentTime=target
    video.playbackRate=rate
  }
  function clearHold() {
    $('#held').hidden=true
    held=false
  }
  function load(key, t, play) {
    clearHold()
    pending=t
    if (key!==loaded) {
      video.pause()
      const url=source(key)
      if (!url) {
        // A deep link may open before the last embedded script has arrived.
        if(document.readyState==='loading') {
          document.addEventListener('DOMContentLoaded',()=>{
            if(film===key && pending!==null) load(key,pending,play)
          },{once:true})
        } else $('#fault').hidden=false
        return
      }
      loaded=key
      $('#fault').hidden=true
      video.setAttribute('aria-label',key==='router'?'RouterOS clip':'Full installation video')
      const cover=poster(films[key])
      if(cover)video.poster=cover
      else video.removeAttribute('poster')
      const track=document.createElement('track')
      track.kind='captions'; track.label='English'; track.srclang='en'
      const vtt=embedded(films[key].captions,'data:text/vtt;base64,')
      video.replaceChildren()
      if(vtt){
        track.src=vtt
        video.append(track)
      }
      video.src=url
      video.defaultPlaybackRate=rate
      video.load()
      if(vtt)track.track.mode=captions?'showing':'hidden'
    }
    seekPending()
    if (play) start()
    else video.pause()
  }
  function navigate(i, key='', play=false, push=true, offset=null, scene='') {
    if (i<0 || i>=steps.length) return
    const mode=compatible(i,key)
    clearHold()
    if (!mode) { video.pause(); pending=null }
    syncPage(i,mode)
    if (push) address(mode,false,scene)
    if (mode) load(mode,scene ? films.full.times[scene] : offset??timeFor(i,mode),play)
    window.scrollTo(0,0)
    if (push || location.hash) heading().focus({preventScroll:true})
  }
  function route(fromHistory=false, play=false) {
    const {i,key,scene,id,topic}=documentHash(location.hash)
    if(i>=0)navigate(i,key,play,false,null,scene)
    else showDocument(id,topic,false,fromHistory||!!location.hash)
  }
  function move(i) {
    if(i<0 || i>=steps.length) return
    navigate(i,film,!video.paused)
  }
  function watchStep() {
    if (film) {if(video.paused)start();return}
    if (returnPoint) {
      const {clip,at,advance}=returnPoint
      navigate(current+Number(advance),clip,true,true,at)
    } else navigate(current,'full',true)
  }
  $('#watch').onclick=watchStep
  $('#show-shot').onclick=()=>{
    if (!film) return
    // Keep a temporary bookmark only while inspecting this step. Explicit jumps and Replay still start at the step boundary.
    if (video.readyState>=1 && !video.ended) {
      video.pause()
      returnPoint={clip:film,advance:held,at:held ? endAt(current,film)+.005 : video.currentTime}
    }
    navigate(current)
  }
  $('#replay').onclick=()=>load(film,timeFor(current,film),true)
  cc.onclick=()=>{
    if (!video.textTracks[0]) return
    video.textTracks[0].mode=captions?'hidden':'showing'
    setCaptionState()
  }
  video.textTracks.addEventListener('change',setCaptionState)
  speed.onchange=()=>{ rate=+speed.value; video.defaultPlaybackRate=video.playbackRate=rate }
  video.onratechange=()=>{
    rate=video.playbackRate
    if (![...speed.options].some(o=>+o.value===rate)) speed.add(new Option(rate+'×',String(rate)))
    speed.value=[...speed.options].find(o=>+o.value===rate).value
  }
  video.onerror=()=>{ $('#fault').hidden=false }
  video.onloadedmetadata=seekPending

  // Match a clip's separate intro to its first mapped step. Keep the native player through all page changes.
  function endAt(i,key) {
    const t=timeFor(i,key)
    const next=steps.findIndex((_,n)=>n>i && timeFor(n,key)>t)
    return next<0?films[key].duration:timeFor(next,key)
  }
  function follow(allowHold=true) {
    if (!film || pending!==null || held || inSeek || video.seeking || video.readyState<1) return
    const t = video.currentTime
    const end=endAt(current,film)
    if (allowHold && pause.checked && !video.paused && end<films[film].duration && t>=end-.075) {
      held=true
      video.pause()
      if(t>=end) video.currentTime=end-.06
      $('#held').hidden=false
      $('#held').textContent='Step paused. Press Play to continue.'
      return
    }
    const startAt=timeFor(current,film)
    if (t+.002>=startAt && t<end) return
    let i=first(film)
    for(let n=i;n<steps.length;n++) if (timeFor(n,film)<=t+.002) i=n
    if (i===current) return
    syncPage(i,film)
    address(film,true)
  }
  function tick() {
    if (video.paused || !film) return
    follow()
    if(!video.paused) raf=requestAnimationFrame(tick)
  }
  video.onplay=()=>{
    if (held) {
      const end=endAt(current,film)
      clearHold()
      video.currentTime=end+.005
    }
    cancelAnimationFrame(raf)
    raf=requestAnimationFrame(tick)
  }
  video.onpause=()=>cancelAnimationFrame(raf)
  video.ontimeupdate=()=>follow()
  // Chromium delivers timeupdate before seeked, after clearing HTMLMediaElement.seeking.
  // Ignore that first update so a user seek or a resume cannot trip the previous boundary.
  video.onseeking=()=>{ inSeek=true }
  video.onseeked=()=>{
    inSeek=false
    if (held && Math.abs(video.currentTime-endAt(current,film))>.25) clearHold()
    follow(false)
  }

  // Native links remain available for sharing, Back and Forward.
  document.addEventListener('click',e=>{
    const a=e.target.closest('a[href^="#"]')
    if (!a || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.button!==0) return
    e.preventDefault()
    if (a.hash==='#reading') {
      const node=page==='guide'?heading():page==='manual'?$('h1',article(currentTopic)):$('#home h1')
      node.focus()
      return
    }
    const {i,key,scene,id,topic}=documentHash(a.hash)
    if(phone.matches && location.hash==='#manual' && a.closest('[data-shelf-id]')){
      try {history.replaceState({manualLink:topic},'')}
      catch {} // A local file reader can disable the History API.
    }
    const match=find.open && results.contains(a) ? question(query.value) : ''
    for (const d of all('dialog[open]')) d.close()
    CSS.highlights?.delete('guide-match')
    const startClip=key==='router' && i===first(key) && a.classList.contains('play')
    if (i>=0) navigate(i,key,!!scene || a.classList.contains('play') || !video.paused,true,startClip?0:null,scene)
    else showDocument(id,topic)
    if(match) revealMatch(match)
  })
  addEventListener('popstate',()=>{
    for(const d of all('dialog[open]')) d.close()
    route(true)
  })

  // One local index covers the installation, task pages and folded help.
  // Operators also look for protocol names and terms used on other platforms.
  // Index them locally without lengthening the labels in the manual.
  const terms={
    goal:'install tod|install linux', gather:'download files|requirements|download archive|download tod|source archive|github releases',
    'verify-files':'checksum|sha256sum', 'agent-install':'ai agent checklist|agent checklist|installation checklist',
    'caddy-site':'caddy|site block', readiness:'health/ready|docker compose',
    'build-mode':'recommended|customize setup',passwords:'compact|database profile|postgresql memory',
    'confirm-install':'web server|reverse proxy|nginx|apache|haproxy|traefik',
    'review-install':'edit setup|cancel installation',https:'https|test https|https certificate',
    deployment:'check services|verify server|ports|firewall ports|network ports|requirements for deployment|retry setup',
    checks:'service checks|check targets|check_targets|certificate expiry|tcp check',
    credentials:'snmp v3|snmp v2c|snmp credentials|device credentials|ssh key|ssh keys|ssh key profile|ssh key profiles|private key|import private key|replace ssh key|ssh key for backups|routeros ssh key|openssh',
    'remote-telemetry':'remote syslog|remote collector|remote telemetry',
    'first-password':'admin login|first_admin_password', 'review-block':'routeros commands|wireguard commands',
    'copy-own':'copy commands', paste:'paste|winbox terminal',
    'sign-in':'login|log in|mfa|2fa|recovery codes|passkeys|emergency kit',
    phone:'pwa|pwa installation|mobile app|pair phone|phone login|use phone|qr code|iphone|android',
    account:'change password|reset password|forgot password|lost secret key|export account', licensing:'plans|pricing|price|isp license|wisp|msp pricing|multi-tenant|multi tenant|bsl|business source license|source available',
    evaluate:'evaluate tod|buying tod|pilot|evaluation|compatibility|privacy|air gap|air gapped|offline installation|internet access|outbound connections|self hosted|self hosted server|self hosted tod|tod self hosted|on premises|own server|run tod on own server',
    'alert-inbox':'acknowledge|active alerts', incidents:'outage|root cause|incident timeline',
    devices:'add device|new router|add router|mikrotik|device inventory',
    'remote-access':'browser winbox|winbox port|winbox permissions|winbox in browser|ssh|remote connection',
    'logs-and-traps':'log messages|device logs|search logs|log viewer', sites:'add site|create site|branches|branch offices|branch',
    wireless:'wifi|wi-fi|signal strength', topology:'network map|map layout',
    'dude-import':'the dude|dude map import|map backup|convert database|open dude export|layout json',
    'dude-monitoring':'imported devices|dude devices', traffic:'bandwidth|interface graph',
    'traffic-flows':'fasttrack|fast track|top talkers|bandwidth users|conversations|top sources|destinations',
    'link-health':'port errors|packet errors|port flapping|flaps', 'scheduled-backups':'router backup|export config',
    'configuration-comparison':'compare backups|config diff',
    'restore-device':'restore|restore backup|rollback router', firmware:'updates routeros|firmware',
    maintenance:'mute alerts|silence alerts|temporarily disable alerts|planned outage|maintenance window',
    audit:'audit trail|change log', channels:'channel|channels|notifications|email alerts|notification channels',
    alerts:'alerts|create alert|alert threshold|alert rules', 'link-alerts':'link down',
    unifi:'unifi|unifi controller|ubiquiti|add unifi|self hosted unifi|unifi self hosted server', proxmox:'virtual machines|connect proxmox',
    syslog:'syslog|send logs|syslog setup', traps:'trap|traps|snmp traps',
    'flow-setup':'netflow|ipfix|sflow|flow setup|traffic flows|flow exporter',
    sender:'assign source|unmatched sender','source-health':'missing data|no packets',
    'wireguard-services':'wireguard|vpn tunnel', organizations:'tenants|new organization',
    users:'permissions|roles|invite user','system-health':'service status|diagnostics',
    'system-email':'smtp|mail server',collector:'telemetry|enable collector|add collector',
    'remote-agent':'remote agent|remote poller|windows agent|linux agent|agent.json|pairing code',
    'agent-build':'build agent from source|windows build|linux build|compile agent|rust agent|cargo build',
    grants:'nats|broker grants','server-backup':'server backup|database backup|backup tod',
    'install-and-upgrade':'upgrade tod|update tod|check updates|server upgrade',
    'server-restore':'recover server|restore database|server backup restore',
    'api-key-routes':'api reference|rest endpoints|scopes','api-keys':'api key|api token',
    'local-agent':'mcp|assistant'
  }
  const normalize=s=>s.toLowerCase().replace(/\s+/g,' ').trim()
    .replace(/\bsnmp\s*v\s*(3|2c)\b/g,'snmp v$1')
    .replace(/\bself[ ‑-]?host(?:ed|ing)?\b/g,'self hosted')
    .replace(/\bon[ ‑-]?prem(?:ises?)?\b/g,'on premises')
  function question(value){
    const text=normalize(value.slice(0,256)).replace(/\?+$/,'')
      .replace(/^(?:please )?(?:can i|is|how (?:do i|can i|to)|where (?:is|are|can i find|do i find|can i|do i)|i want to) /,'')
      .replace(/\buni[- ]fi\b/g,'unifi').replace(/\bwin box\b/g,'winbox')
      .replace(/\b(?:set up|configure|configuring)\b/g,'setup')
    return text.split(' ').filter(w=>!['a','an','the','my','your','for','to'].includes(w)).join(' ')||text
  }
  const entries=[...reader,...topics].map((el,n)=>{
    const guide=n<reader.length
    const {id,title,chapter}=guide?steps[n]:{id:el.dataset.ref,title:$('h1',el).textContent,chapter:el.dataset.group+' · '+el.dataset.section}
    // Keep checklist commands searchable without ranking them above a topic's own guidance.
    const extra=$('details.site-only pre',el)
    const body=all('h1,h2,li,p,code,pre,summary,aside,.cap,figcaption,img,td,th',el)
      .filter(x=>!extra?.contains(x)).map(x=>x.alt||x.textContent).join(' ')
    const aliases=terms[id] ? terms[id].split('|').map(question) : []
    const label=question(title)
    const keywords=[label,id.replaceAll('-',' '),...aliases].join(' ')
    const text=normalize([guide?n+1:'',chapter,title,body,keywords].join(' '))
    const tokens=new Set(text.split(/[^\p{L}\p{N}_]+/u))
    return {id,title,chapter,n,guide,aliases,label,keywords,text,tokens,extra:normalize(extra?.textContent||'')}
  })
  function revealMatch(q) {
    // Score individual paragraphs so a hit in folded troubleshooting leads straight to the answer.
    const words=[...new Set(q.split(' '))]
    const active=page==='guide'?block():article(currentTopic)
    let best=0, node
    for (const el of all('h1,.context,p,h2,li,summary,aside,pre,.cap,figcaption,img,th,td',active)) {
      const content=el.tagName==='LI' && el.querySelector(':scope > details')
        ? Array.from(el.childNodes,n=>n.tagName==='DETAILS'?'':n.textContent).join(' ')
        : el.alt||el.textContent
      const value=normalize(content)
      const score=value.includes(q) ? words.length+1 : words.filter(t=>value.includes(t)).length
      if (score>best) { best=score;node=el }
    }
    if (!node) return
    const figure=node.closest('.figures figure')
    if (figure) {
      const pos=stepImages.indexOf($('img',figure))
      if (film) $('#show-shot').click()
      showSlide(pos)
      return
    }
    const group=groups.get(node.closest('.walkthrough'))
    if (group) group.select(group.shots.indexOf($('img',node.closest('figure'))))
    const detail=node.closest('details')
    if (detail) {
      detail.open=true
      $('summary',detail).focus({preventScroll:true})
    }
    if (CSS.highlights && window.Highlight) {
      const marker=new Highlight()
      const walker=document.createTreeWalker(node,NodeFilter.SHOW_TEXT)
      for(let part=walker.nextNode();part;part=walker.nextNode()) {
        const str=part.data.toLocaleLowerCase()
        for(const term of str.includes(q)?[q]:words) {
          const start=str.indexOf(term)
          if (start<0 || start+term.length>part.length) continue
          const r=new Range()
          r.setStart(part,start);r.setEnd(part,start+term.length);marker.add(r)
        }
      }
      if(marker.size) CSS.highlights.set('guide-match',marker)
    }
    const rect=node.getBoundingClientRect()
    const bound=page==='guide'?instructions.getBoundingClientRect():{top:80,bottom:innerHeight-28}
    if(rect.height && (rect.top<bound.top || rect.bottom>bound.bottom)) node.scrollIntoView({block:'center'})
  }
  function filter() {
    const title=normalize(query.value), q=question(query.value), words=[...new Set(q.split(' '))]
    const rank=entry=>{
      if(normalize(entry.title)===title)return -1
      if(!q || entry.aliases.includes(q))return 0
      if(entry.label===q)return 1
      if(words.some(w=>!entry.text.includes(w)))return 12
      // Match whole words before fragments such as "ports" inside "reports".
      const partial=words.every(w=>entry.tokens.has(w))?0:5
      if(entry.label.includes(q))return partial+2
      if(words.every(w=>entry.label.includes(w)))return partial+3
      if(words.every(w=>entry.keywords.includes(w)))return partial+4
      return partial+(entry.text.includes(q)?5:6)
    }
    const rows=entries.filter(e=>(!stepOnly||e.guide)&&words.every(w=>e.text.includes(w)||e.extra.includes(w)))
    if(q) rows.sort((a,b)=>rank(a)-rank(b))
    let last=''
    const list=document.createDocumentFragment()
    for(const {id,title,chapter,n,guide} of rows){
      const heading=guide&&!stepOnly?'Installation · '+chapter:chapter
      if(heading!==last)list.append(element('h3',heading))
      last=heading
      const order=element('span',guide?String(n+1):icon('book'))
      order.className='order'
      const link=element('a',order,title)
      link.href=guide?linkTo(n):'#manual/'+encodeURIComponent(id)
      if(page==='guide'&&guide&&n===current)link.setAttribute('aria-current','step')
      if(page==='manual'&&!guide&&currentTopic===id)link.setAttribute('aria-current','page')
      list.append(link)
    }
    results.replaceChildren(rows.length?list:element('p','No results. Try a shorter search.'))
    pick=-1
    results.scrollTop=0
    if (q) $('#matches').textContent=rows.length+(rows.length===1?' result':' results')
  }
  function openFind(search){
    video.pause()
    stepOnly=!search
    $('#find-title').textContent=search?'Search the V10 manual':'Installation steps'
    query.placeholder=search?'Find a task or command':'Find a step'
    query.value=''
    filter()
    find.showModal()
    if (search) query.focus()
    else {
      const picked=$('[aria-current]',results)
      picked?.focus({preventScroll:true})
      picked?.scrollIntoView({block:'center'})
    }
  }
  $('#jump').onclick=()=>openFind(false)
  $('#search').onclick=$('#topic-search').onclick=()=>openFind(true)
  query.oninput=filter
  query.onkeydown=e=>{
    const rows=all('a',results)
    if (!rows.length) return
    if(e.key==='Enter') { e.preventDefault(); rows[Math.max(0,pick)].click(); return }
    if (!['ArrowDown','ArrowUp'].includes(e.key)) return
    e.preventDefault()
    rows[pick]?.classList.remove('picked')
    pick=Math.max(0,Math.min(rows.length-1,pick+(e.key==='ArrowDown'?1:-1)))
    rows[pick].classList.add('picked')
    rows[pick].scrollIntoView({block:'nearest'})
    $('#matches').textContent=rows[pick].innerText
  }
  addEventListener('keydown',e=>{
    if(e.defaultPrevented || e.altKey || e.shiftKey || $('dialog[open]')) return
    if((e.metaKey || e.ctrlKey) && e.key.toLowerCase()==='k') {e.preventDefault();openFind(true);return}
    if(e.ctrlKey || e.metaKey || e.target.closest('input,select,textarea,video,[contenteditable]')) return
    if(e.key==='/') {e.preventDefault();openFind(true);return}
    if(page==='guide' && (e.key==='ArrowLeft' || e.key==='ArrowRight')){
      if (getSelection()?.toString()) return
      e.preventDefault()
      move(current+(e.key==='ArrowRight'?1:-1))
    }
  })

  for(const dialog of all('dialog')) {
    $('.close',dialog).onclick=()=>dialog.close()
    dialog.addEventListener('click',e=>{
      if (e.target!==dialog) return
      const r=dialog.getBoundingClientRect()
      if(e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom) dialog.close()
    })
  }
  // Zoom around the point the reader chose; arrow keys and native scrolling also pan the screenshot.
  function size(actual, point) {
    let x=.5,y=.5
    if(point?.clientX && !pan.classList.contains('actual')) {
      const r=zoomed.getBoundingClientRect()
      const k=Math.min(r.width/zoomed.naturalWidth,r.height/zoomed.naturalHeight)
      x+=(point.clientX-r.left-r.width/2)/(zoomed.naturalWidth*k)
      y+=(point.clientY-r.top-r.height/2)/(zoomed.naturalHeight*k)
    }
    pan.classList.toggle('actual',actual)
    $('#size').textContent=actual?'Fit image':'Actual size'
    pan.scrollTo(actual?x*pan.scrollWidth-pan.clientWidth/2:0,actual?y*pan.scrollHeight-pan.clientHeight/2:0)
  }
  const groups=new Map()
  for(const parent of all('.walkthrough')) {
    const images=all('figure',parent)
    const shots=images.map(f=>$('img',f))
    if (shots.length===1) continue
    const nav=document.createElement('div')
    nav.className='gallery shots'
    const prev=element('button',icon('left')), next=element('button',icon('right'))
    prev.setAttribute('aria-label','Previous screenshot')
    next.setAttribute('aria-label','Next screenshot')
    const status=element('span')
    status.setAttribute('role','status')
    nav.append(prev,status,next)
    parent.append(nav)
    for(const img of shots){
      const reserve=document.createElement('span')
      reserve.className='reserve-caption'
      reserve.setAttribute('aria-hidden','true')
      reserve.textContent=img.alt
      parent.append(reserve)
    }
    let active=0
    function select(n) {
      if (n<0||n>=images.length)return
      active=n
      prev.disabled=n===0
      next.disabled=n===images.length-1
      images.forEach((f,i)=>f.hidden=n!==i)
      status.textContent=(n+1)+' / '+images.length
      speak(shots[n].alt)
    }
    prev.onclick=()=>select(active-1)
    next.onclick=()=>select(active+1)
    groups.set(parent,{shots,select})
    select(0)
  }
  let gallery=[], photo=0, activeGroup=null
  function picture(n) {
    photo=n
    const img=gallery[photo]
    zoomed.src=img.src
    zoomed.alt=img.alt
    $('#zoom-title').textContent=img.alt
    $('#viewer .gallery').hidden=gallery.length<2
    $('#img-count').textContent=(photo+1)+' of '+gallery.length
    $('#img-prev').disabled=photo===0
    $('#img-next').disabled=photo===gallery.length-1
    size(false)
  }
  function enlarge(img) {
    if (!img) return
    video.pause()
    activeGroup=groups.get(img.closest('.walkthrough'))
    gallery=activeGroup?.shots||(page==='guide'?stepImages:[])
    if (!gallery.includes(img)) gallery=[img]
    picture(gallery.indexOf(img))
    viewer.showModal()
  }
  $('#img-prev').onclick=()=>picture(photo-1)
  $('#img-next').onclick=()=>picture(photo+1)
  viewer.addEventListener('keydown',e=>{
    if (pan.classList.contains('actual') || gallery.length<2) return
    if (e.key==='ArrowLeft' && photo>0) {e.preventDefault();picture(photo-1)}
    if (e.key==='ArrowRight' && photo<gallery.length-1) {e.preventDefault();picture(photo+1)}
  })
  $('#size').onclick=()=>size(!pan.classList.contains('actual'))
  zoomed.onclick=e=>size(!pan.classList.contains('actual'),e)
  $('#zoom').onclick=$('#picture').onclick=()=>enlarge(stepImages[slide])
  viewer.addEventListener('close',()=>{
    if (gallery===stepImages) showSlide(photo)
    if (activeGroup){
      activeGroup.select(photo)
      activeGroup.shots[photo].closest('button').focus({preventScroll:true})
      activeGroup=null
    }
  })
  for (const b of all('button.shot')) {
    const img=$('img',b)
    b.setAttribute('aria-label','Enlarge screenshot. '+img.alt)
    b.onclick=()=>enlarge(img)
  }
  for (const b of all('button.copy')) b.onclick=async()=>{
    const code=$('code',b.closest('.snippet'))
    let ok=false
    try { await navigator.clipboard.writeText(code.textContent);ok=true }
    catch {
      const sel=getSelection(), r=document.createRange()
      r.selectNodeContents(code);sel.removeAllRanges();sel.addRange(r)
      try {ok=document.execCommand('copy')} catch {}
      if (ok) sel.removeAllRanges()
    }
    $('span',b).textContent=ok?'Copied':'Selected'
    b.classList.toggle('ok',ok)
    speak(ok?'Copied.':'Text selected. Use your copy shortcut.')
    clearTimeout(b.timer)
    b.timer=setTimeout(()=>{b.classList.remove('ok');$('span',b).textContent='Copy'},2100)
  }

  const fileTab=location.protocol==='file:' && films.full.src
  for(const key of ['full','router']) {
    const film=films[key]
    const title=key==='full'?'Full installation':'RouterOS clip'
    const img=element('img')
    img.loading='lazy'
    img.decoding='async'
    img.alt=''
    const cover=poster(film)
    if(cover)img.src=cover
    const time=element('span',icon('play'),'Play · '+clock(film.duration))
    time.className='time'
    const play=element('button',img,element('div',element('h3',title),time))
    play.onclick=()=>{
      library.close()
      navigate(first(key),key,true,true,0)
    }
    const save=element('a',icon(fileTab?'external':'download'),fileTab?'Open MP4':'Save MP4')
    save.className='flat mp4'
    save.href='#'
    save.setAttribute('aria-label',title+' MP4')
    if (fileTab) {save.target='_blank';save.rel='noopener'}
    else save.download=film.name+'.mp4'
    save.onclick=e=>{
      const url=source(key)
      if (url) save.href=url
      else {e.preventDefault();speak('The video is still loading. Try again in a moment.')}
    }
    const saves=element('div',save)
    saves.className='saves'
    const subs=fileTab?embedded(film.localSubs,'data:text/plain;base64,'):
      film.src?mediaFile(film.subs,'.srt'):embedded(film.subs,'data:text/plain;base64,')
    if(subs){
      const srt=element('a',icon('download'),'Captions (.srt)')
      srt.className='flat srt'
      srt.setAttribute('aria-label',title+' English captions')
      srt.download=film.name+'.srt'
      srt.href=subs
      saves.append(srt)
    }
    const item=element('div',play,saves)
    item.className='movie'
    $('#film-list').append(item)
  }
  for(const [key,name,title] of [['pdf',pdf,'Installation guide'],['manual',manualPdf,'Product manual']]){
    if (!name) continue
    const a=element('a',icon(fileTab?'external':'download'),element('span',title+' (PDF)'))
    a.id=key==='pdf'?'book':'manual-book'
    a.className='pdf-download'
    a.href=films.full.src?encodeURIComponent(name):'#'
    if(fileTab) {a.target='_blank';a.rel='noopener'}
    else a.download=name
    if(!films.full.src) a.onclick=e=>{
      const url=source(key)
      if(url) a.href=url
      else {e.preventDefault();speak('The PDF is still loading. Try again in a moment.')}
    }
    library.append(a)
  }
  $('#movies').onclick=()=>{video.pause();library.showModal()}
  $('#book-top').hidden=!pdf
  $('#book-top').onclick=()=>$('#book').click()
  $('#product-pdf').hidden=!manualPdf
  $('#product-pdf').onclick=()=>$('#manual-book').click()
  if (!pdf && !manualPdf) $('#lib-title').textContent=$('#movies span').textContent='Videos'
  let folded=[],printTitle=''
  addEventListener('beforeprint',()=>{
    video.pause()
    printTitle=document.title
    if (html.classList.contains('printing')) document.title=brand+' · Product manual'
    folded=all('#instructions details:not([open]), #reference article details:not([open])')
    folded.forEach(d=>d.open=true)
  })
  addEventListener('afterprint',()=>{
    folded.forEach(d=>d.open=false)
    folded=[]
    if (printTitle) document.title=printTitle
    html.classList.remove('printing')
  })
  $('#print-topic').onclick=()=>window.print()
  $('#print-all').onclick=()=>{
    html.classList.add('printing')
    window.print()
  }
  html.classList.add('ready')
  route()
})()
