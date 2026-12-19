const $ = id => document.getElementById(id);
const API_BASE = String(window.DPD_API_BASE || '').replace(/\/+$/, '');
const apiUrl = path => API_BASE + path;
const SAVED_REPORTS_KEY = 'dark-pattern-detector.saved-reports.v1';
const readSavedReports = () => {
  try { const rows = JSON.parse(localStorage.getItem(SAVED_REPORTS_KEY) || '[]'); return Array.isArray(rows) ? rows : []; }
  catch { return []; }
};
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};
let mode = 'screenshot', qrMode = false;
let file = null, objectUrl = null, report = null, busy = false, catalog = [], filter = 'All';
let cameraStream = null, cameraTimer = null, cameraRun = 0, cameraDetector = null;
const message = text => { $('message').textContent = text; };

function stopQrCamera() {
  cameraRun++;
  if (cameraTimer) clearTimeout(cameraTimer);
  cameraTimer = null;
  cameraDetector = null;
  if (cameraStream) cameraStream.getTracks().forEach(track => track.stop());
  cameraStream = null;
  $('qr-video').srcObject = null;
  $('qr-camera').hidden = true;
  $('camera-start').hidden = mode !== 'qr';
  $('camera-start').disabled = busy;
}
function normalizeQrUrl(value) {
  const text = String(value || '').trim();
  const candidate = /^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : 'https://' + text;
  const url = new URL(candidate);
  if (!['http:', 'https:'].includes(url.protocol) || !url.hostname.includes('.')) throw new Error('This QR code does not contain a valid website URL.');
  return url.href;
}
async function submitDecodedQrUrl(value) {
  let url;
  try { url = normalizeQrUrl(value); }
  catch (error) { stopQrCamera(); message(error.message); return; }
  stopQrCamera();
  switchMode('website');
  $('url-input').value = url;
  message('QR code detected. Scanning its website destination…');
  $('url-form').requestSubmit();
}
async function scanCameraFrame(runId) {
  if (!cameraStream || runId !== cameraRun || busy) return;
  const video = $('qr-video');
  if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || !video.videoWidth) {
    cameraTimer = setTimeout(() => scanCameraFrame(runId), 350);
    return;
  }
  try {
    if (cameraDetector) {
      const codes = await cameraDetector.detect(video);
      const value = codes.find(code => code.rawValue)?.rawValue;
      if (value) { await submitDecodedQrUrl(value); return; }
    } else {
      const canvas = document.createElement('canvas');
      canvas.width = video.videoWidth; canvas.height = video.videoHeight;
      canvas.getContext('2d').drawImage(video, 0, 0);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.82));
      if (blob && runId === cameraRun) {
        const form = new FormData();
        form.append('image', new File([blob], 'camera-qr.jpg', {type:'image/jpeg'}));
        const response = await fetchWithTimeout(apiUrl('/api/qr'), {method:'POST',body:form}, 30000);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'The camera image could not be scanned.');
        if (data.job_id) {
          stopQrCamera(); setBusy(true); message('QR code detected. Scanning its website destination…');
          try { report = await waitForJob(data.job_id, Date.now() + 5 * 60 * 1000); renderReport(report); message('QR destination scan complete.'); }
          finally { setBusy(false); }
          return;
        }
        if (data.qr_codes?.length) {
          stopQrCamera(); report = data; renderReport(report); message('QR code decoded.');
          return;
        }
      }
    }
  } catch (error) {
    if (runId !== cameraRun) return;
    if (error.name === 'NotFoundError' || /no qr code/i.test(error.message || '')) {
      // Keep looking; most frames do not contain a readable QR code.
    } else {
      $('qr-camera-status').textContent = error.message || 'Could not read this camera frame.';
    }
  }
  if (runId === cameraRun && cameraStream) cameraTimer = setTimeout(() => scanCameraFrame(runId), cameraDetector ? 250 : 1000);
}
async function startQrCamera() {
  if (busy || cameraStream) return;
  if (!navigator.mediaDevices?.getUserMedia) {
    message('Camera access is unavailable. Open this site over HTTPS or use Upload QR Code.');
    return;
  }
  const runId = ++cameraRun;
  $('camera-start').disabled = true;
  $('qr-camera').hidden = false;
  $('qr-camera-status').textContent = 'Requesting camera permission…';
  message('');
  try {
    const stream = await navigator.mediaDevices.getUserMedia({audio:false,video:{facingMode:{ideal:'environment'},width:{ideal:1280},height:{ideal:720}}});
    if (runId !== cameraRun) { stream.getTracks().forEach(track => track.stop()); return; }
    cameraStream = stream;
    $('qr-video').srcObject = stream;
    await $('qr-video').play();
    if ('BarcodeDetector' in window) {
      try { cameraDetector = new BarcodeDetector({formats:['qr_code']}); } catch { cameraDetector = null; }
    }
    $('camera-capture').hidden = Boolean(cameraDetector);
    $('qr-camera-status').textContent = cameraDetector
      ? 'Point the camera at a QR code. Scanning starts automatically.'
      : 'Point the camera at a QR code, then choose Capture and scan.';
    $('camera-start').hidden = true;
    scanCameraFrame(runId);
  } catch (error) {
    stopQrCamera();
    const guidance = error.name === 'NotAllowedError' || error.name === 'PermissionDeniedError'
      ? 'Camera permission was denied. Allow camera access in your browser settings, or use Upload QR Code.'
      : error.name === 'NotFoundError' || error.name === 'DevicesNotFoundError'
        ? 'No camera was found on this device. Use Upload QR Code instead.'
        : error.name === 'NotReadableError' || error.name === 'TrackStartError'
          ? 'The camera is busy or unavailable. Close other apps using it and try again.'
          : 'Could not open the camera. Check browser permissions, or use Upload QR Code.';
    message(guidance);
  } finally {
    if (runId === cameraRun) $('camera-start').disabled = busy;
  }
}
async function captureQrCameraFrame() {
  if (!cameraStream || busy) return;
  try {
    const video = $('qr-video');
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth; canvas.height = video.videoHeight;
    canvas.getContext('2d').drawImage(video, 0, 0);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.9));
    if (!blob) throw new Error('Could not capture a camera frame. Try again.');
    stopQrCamera();
    const form = new FormData(); form.append('image', new File([blob], 'camera-qr.jpg', {type:'image/jpeg'}));
    setBusy(true); message('Checking the camera image for a QR code…');
    const response = await fetchWithTimeout(apiUrl('/api/qr'), {method:'POST',body:form}, 90000);
    let data = await response.json();
    if (!response.ok) throw new Error(data.error || 'The QR code could not be scanned.');
    if (data.job_id) data = await waitForJob(data.job_id, Date.now() + 5 * 60 * 1000);
    report = data; renderReport(report); message('QR scan complete.');
  } catch (error) { message(error.message || 'Could not scan this camera image.'); }
  finally { setBusy(false); }
}

function setFile(next) {
  if (busy || !next) return;
  if (cameraStream) stopQrCamera();
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(next.type)) {
    message('Choose a PNG, JPG or WebP image.'); return;
  }
  if (next.size > 10 * 1024 * 1024 || next.size === 0) {
    message('Choose a non-empty image under 10 MB.'); return;
  }
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  qrMode = mode === 'qr'; file = next; objectUrl = URL.createObjectURL(next); report = null;
  $('thumb').src = objectUrl;
  $('filename').textContent = next.name;
  $('filesize').textContent = (next.size / 1024).toFixed(1) + ' KB';
  $('selection').hidden = false;
  $('results').hidden = true;
  message('Image ready to analyze.');
}
function clearFile() {
  if (busy) return;
  file = null; report = null;
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  objectUrl = null;
  $('file-input').value = '';
  $('thumb').removeAttribute('src');
  $('report-image').removeAttribute('src');
  $('selection').hidden = true; $('results').hidden = true; message('');
}
$('file-input').addEventListener('change', e => setFile(e.target.files[0]));
$('camera-start').addEventListener('click', startQrCamera);
$('camera-stop').addEventListener('click', () => { stopQrCamera(); message('Camera scanner closed.'); });
$('camera-capture').addEventListener('click', captureQrCameraFrame);
window.addEventListener('pagehide', stopQrCamera);
$('clear').addEventListener('click', clearFile);
const zone = $('dropzone');
['dragenter', 'dragover'].forEach(name => zone.addEventListener(name, e => {
  e.preventDefault(); if (!busy) zone.classList.add('dragging');
}));
['dragleave', 'drop'].forEach(name => zone.addEventListener(name, e => {
  e.preventDefault(); zone.classList.remove('dragging');
}));
zone.addEventListener('drop', e => setFile(e.dataTransfer.files[0]));
window.addEventListener('dragover', e => e.preventDefault());
window.addEventListener('drop', e => e.preventDefault());

function setBusy(value) {
  busy = value;
  ['run', 'clear', 'sample', 'file-input', 'url-run', 'url-input', 'camera-start', 'camera-capture'].forEach(id => { if ($(id)) $(id).disabled = value; });
  document.querySelectorAll('[data-mode]').forEach(b => { b.disabled = value; });
  $('run').textContent = value ? 'Analyzing…' : 'Analyze image';
}
function highlight(index) {
  document.querySelectorAll('.finding, .overlay').forEach(node => {
    node.classList.toggle('active', Number(node.dataset.index) === index);
  });
}
function position(node, box) {
  const [x,y,w,h] = box;
  Object.assign(node.style, {left: (x*100)+'%', top: (y*100)+'%', width: (w*100)+'%', height: (h*100)+'%'});
}
function showEvidencePage(data, pageIndex = 0, active = -1) {
  const page = data.pages?.[pageIndex];
  const src = page?.image ? 'data:image/jpeg;base64,' + page.image :
    (!data.pages && data.scan_type !== 'History' ? objectUrl : null);
  $('image-panel').hidden = !src;
  $('overlays').replaceChildren();
  if (!src) return;
  $('report-image').src = src;
  $('page-select').value = String(pageIndex);
  data.findings.forEach((f, index) => {
    if ((f.page_index || 0) !== pageIndex || !f.box) return;
    const overlay = el('button','overlay');
    overlay.type = 'button'; overlay.dataset.index = index;
    overlay.setAttribute('aria-label', 'Highlight ' + f.category + ' evidence');
    position(overlay, f.box);
    overlay.addEventListener('click', () => highlight(index));
    $('overlays').append(overlay);
  });
  highlight(active);
}
function renderReport(data, historical = false) {
  if (historical) data = {...data, scan_type: 'History'};
  $('overlays').replaceChildren();
  $('findings').replaceChildren();
  $('qr-results').replaceChildren();
  $('unassessed').replaceChildren();
  const count = data.findings.length;
  const observations = [...(data.observations || []), ...(data.pages || []).flatMap(p => p.observations || [])];
  const overview = data.overview || {risk:'Inconclusive', outcome:'Inconclusive', severity:{High:0,Medium:0,Low:0}, categories:{}};
  $('report-overview').replaceChildren();
  [['Overall outcome', overview.outcome || overview.risk], ['Findings', count], ...['High','Medium','Low'].map(k => [k,overview.severity[k] || 0])]
    .forEach(([label,value]) => {
      const item = el('div','metric'); item.append(el('span','',label), el('b','',String(value)));
      $('report-overview').append(item);
    });
  $('report-meta').replaceChildren();
  $('report-meta').append(el('p','', [data.scan_type, data.scan_date, data.url].filter(Boolean).join(' · ')));
  const cats = Object.entries(overview.categories || {}).map(([k,v]) => k + ' (' + v + ')').join(' · ');
  if (cats) $('report-meta').append(el('p','', 'Categories · ' + cats));
  observations.slice(0,8).forEach(o => $('report-meta').append(el('p','',
    'Supporting observation · ' + o.kind + (Number.isFinite(o.score) ? ' · model signal ' + Math.round(o.score * 100) + '/100' : '') + ' · “' + o.text + '”')));
  if (data.pages) {
    const details = el('details','limits');
    details.append(el('summary','','Pages, interactions and limitations'));
    if (data.crawl) {
      const c = data.crawl;
      details.append(el('p','',`Crawl coverage · ${c.pages_scanned} pages scanned / ${c.pages_discovered} discovered · depth ${c.max_depth_reached} of ${c.max_depth} · limit ${c.max_pages} pages / ${c.max_seconds}s`));
      details.append(el('p','',`Extracted visible text · ${(data.pages || []).reduce((n,p) => n + (p.dom_text_chars || 0), 0)} DOM characters and ${(data.pages || []).reduce((n,p) => n + (p.ocr_text_chars || 0), 0)} OCR characters.`));
      details.append(el('p','',`Sitemap · ${c.sitemap_found ? 'found' : 'not found'} (${c.sitemap_urls_discovered} same-site URLs) · robots.txt · ${c.robots_txt_found ? 'read and honored' : 'not found or unavailable'} · blocked by its rules ${c.robots_blocked}`));
      if (c.page_limit_reached || c.time_limit_reached) details.append(el('p','',`Coverage limit reached · ${[c.page_limit_reached && 'page cap', c.time_limit_reached && 'time cap'].filter(Boolean).join(' and ')}`));
    }
    (data.pages || []).forEach(p => details.append(el('p','',p.phase + ' · ' + p.url + ' · ' + p.element_count + ' visible elements · ' + (p.model_candidate_count || 0) + ' readable text snippets · DOM ' + (p.dom_text_chars || 0) + ' chars (' + (p.text_node_fallback_items || 0) + ' text-node fallback items) · OCR ' + (p.ocr_text_chars || 0) + ' chars · ' + Object.entries(p.controls || {}).map(([k,v]) => `${k} ${v}`).join(', ') + (p.image_error ? ' · ' + p.image_error : ''))));
    (data.interactions || []).forEach(i => details.append(el('p','',i.action + ' · ' + i.url)));
    (data.inaccessible || []).forEach(i => details.append(el('p','', 'Not inspected · ' + i.url + ' · ' + i.reason)));
    (data.limitations || []).forEach(i => details.append(el('p','',i)));
    (data.errors || []).forEach(i => details.append(el('p','', 'Scan limitation · ' + i)));
    $('report-meta').append(details);
  }
  const selectPage = $('page-select');
  selectPage.replaceChildren(); selectPage.hidden = !data.pages?.length;
  (data.pages || []).forEach((p,i) => {
    const option = el('option','',p.phase + ' · ' + p.url); option.value = i; selectPage.append(option);
  });
  selectPage.onchange = () => showEvidencePage(data, Number(selectPage.value));
  $('save-report').hidden = historical || !data.report_id;
  $('save-report').disabled = false; $('save-report').textContent = 'Save to history';
  const outcome = overview.outcome || overview.risk;
  const outcomeMessage = outcome === 'No Dark Patterns Detected'
    ? `The inspected content produced no sufficiently supported dark-pattern signals. ${overview.pages_inspected || data.pages?.length || 0} page states were inspected${overview.coverage_complete === false ? ' with partial crawl coverage' : ''}; this does not establish that the full site is free of patterns.`
    : outcome === 'Dark Patterns Detected'
      ? `${count} potential finding(s)${observations.length ? ` and ${observations.length} separate observation(s)` : ''} need human review. Scores describe model signals and do not establish deceptive intent.`
      : outcome === 'Detected'
        ? `${count} finding(s) met the detector's supported evidence criteria.`
        : 'The scan did not gather enough readable evidence for a reliable result. Check the scan limitations and try another public page.';
  $('summary').textContent = data.scan_type === 'QR'
    ? (data.qr_codes?.length ? 'QR code decoded. Its destination was not opened.' : 'No QR code was detected in this image.')
    : (data.scan_source === 'QR' ? 'QR destination scanned with the website crawler. ' : '') + outcomeMessage;
  if (!count) {
    const empty = el('div','empty-state');
    const qrDecoded = data.scan_type === 'QR' && Boolean(data.qr_codes?.length);
    const qrEmpty = data.scan_type === 'QR' && !qrDecoded;
    empty.append(el('h3','',qrDecoded ? 'QR code decoded' : qrEmpty ? 'No QR code detected' : observations.length ? 'No supported category finding' : outcome === 'No Dark Patterns Detected' ? 'No dark patterns detected in inspected content' : 'Insufficient evidence'),
      el('p','',qrDecoded ? 'The decoded content is shown below. Website URLs are scanned automatically.' : qrEmpty ? 'Try a sharper image with all four edges visible.' : observations.length ? 'Review the separate observations above. Verify each claim independently.' : outcome === 'No Dark Patterns Detected' ? 'The pages inspected did not contain evidence that met the detector criteria.' : 'Try a clearer screenshot or another public page.'));
    $('findings').append(empty);
  }
  data.findings.forEach((f, index) => {
    const card = el('article','finding');
    card.dataset.index = index;
    card.style.setProperty('--reveal-delay', Math.min(index, 5) * 55 + 'ms');
    card.dataset.impact = String(f.severity).toLowerCase();
    card.style.setProperty('--score', Math.round(f.score * 100) + '%');
    const head = el('div','finding-head');
    head.append(el('h3','',f.category), el('span','tag',f.status), el('span','tag',f.severity + ' impact'));
    const evidencePage = data.pages?.[f.page_index || 0];
    const hasEvidenceImage = data.pages ? Boolean(evidencePage?.image) : data.scan_type !== 'History' && Boolean(objectUrl);
    const select = hasEvidenceImage ? el('button','text-button','Highlight evidence') : null;
    if (select) {
      select.type = 'button'; select.addEventListener('click', () => {
        showEvidencePage(data, f.page_index || 0, index);
        $('image-panel').scrollIntoView({block:'nearest'});
      });
    }
    card.append(head, el('blockquote','',f.text), el('p','',f.reason),
      el('p','advice','What to check · ' + f.advice),
        el('p','score', f.score_type === 'none' ? (f.source || 'Rule') + ' · no ML confidence' :
        f.score_type === 'uncalibrated_visual_score' ? 'Visual model suggestion · uncalibrated' :
        'Text signal ' + Math.round(f.score*100) + '/100 · ' + (f.source || 'Text and layout')),
      ...(select ? [select] : []));
    if (Number.isFinite(f.score) && !['none', 'uncalibrated_visual_score'].includes(f.score_type)) {
      card.querySelector('.score').classList.add('signal-meter');
    }
    if (f.page_url) card.append(el('p','score', f.phase + ' · ' + f.page_url));
    if (f.prediction) card.append(el('p','score', 'Text model class · ' + f.prediction));
    if (hasEvidenceImage) card.addEventListener('click', () => showEvidencePage(data, f.page_index || 0, index));
    $('findings').append(card);
  });
  showEvidencePage(data, 0, count ? 0 : -1);
  if (data.scan_type === 'QR' && !data.qr_codes?.length) {
    $('qr-results').append(el('p','empty-state','No QR code decoded. Try a sharper image with all four edges visible.'));
  }
  (data.qr_codes || []).forEach(q => {
    const box = el('div','empty-state qr-result');
    box.append(el('h3','','Decoded QR content'), el('p','',q.text), el('p','',data.scan_source === 'QR' ? 'Website destination scanned below.' : 'Destination was not opened.'));
    if (q.destination) {
      box.append(el('p','',q.destination.note), el('p','', (q.destination.flags || []).join(' · ')));
      if (q.destination.valid && data.scan_source !== 'QR') {
        const scan = el('button','browse','Review website scan');
        scan.type = 'button'; scan.onclick = () => {
          switchMode('website'); $('url-input').value = q.destination.url;
          $('detector').scrollIntoView({block:'start'});
          message('Destination shown above. Select Scan website to proceed.');
        }; box.append(scan);
      }
    }
    $('qr-results').append(box);
  });
  (data.unassessed || []).forEach(u => {
    const row = el('div','');
    row.append(el('b','',u.category), el('p','',u.status + ' · ' + u.reason));
    $('unassessed').append(row);
  });
  $('results').hidden = false;
  $('results').scrollIntoView({behavior:'auto', block:'start'});
}
async function runAnalysis() {
  if (!file || busy) return;
  setBusy(true); message(qrMode ? 'Reading QR code and checking its destination.' : 'Uploading screenshot for analysis…');
  $('results').hidden = true; report = null;
  try {
    const form = new FormData(); form.append('image', file);
    const response = qrMode
      ? await fetchWithTimeout(apiUrl('/api/qr'), {method:'POST', body:form}, 90000)
      : await fetchWithTimeout(apiUrl('/api/screenshot/scan'), {method:'POST', body:form}, 90000);
    let data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Analysis failed.');
    if (data.job_id) data = await waitForJob(data.job_id, Date.now() + 5 * 60 * 1000);
    report = data; message('Analysis complete.'); renderReport(data);
  } catch (err) {
    message(err.message || 'Could not reach the local analysis service.');
  } finally { setBusy(false); }
}
$('run').addEventListener('click', runAnalysis);
$('sample').addEventListener('click', async () => {
  if (busy) return;
  const c = document.createElement('canvas'); c.width = 1000; c.height = 620;
  const ctx = c.getContext('2d');
  ctx.fillStyle = '#faf8f1'; ctx.fillRect(0,0,1000,620);
  ctx.fillStyle = '#1c2c3a'; ctx.font = 'bold 36px Arial'; ctx.fillText('Maison Market',55,65);
  ctx.fillStyle = '#d2d7cd'; ctx.fillRect(55,90,890,2);
  ctx.fillStyle = '#1c2c3a'; ctx.font = 'bold 48px Arial'; ctx.fillText('Your order',55,160);
  ctx.font = '28px Arial'; ctx.fillText('Everyday tote',55,222); ctx.fillText('$48',865,222);
  ctx.fillStyle = '#fff0e3'; ctx.fillRect(55,260,890,120);
  ctx.fillStyle = '#963421'; ctx.font = 'bold 34px Arial';
  ctx.fillText('FLASH SALE | LIMITED TIME ONLY',80,311);
  ctx.font = '26px Arial'; ctx.fillText('Offer ends in 04:59',80,352);
  ctx.fillStyle = '#1c2c3a'; ctx.fillRect(55,420,890,65);
  ctx.fillStyle = 'white'; ctx.font = 'bold 27px Arial'; ctx.fillText('Continue to payment',80,462);
  ctx.fillStyle = '#52616a'; ctx.font = '22px Arial'; ctx.fillText('Fictional example for testing',55,555);
  const blob = await new Promise(resolve => c.toBlob(resolve,'image/png'));
  if (!blob) { message('Could not create the sample image.'); return; }
  setFile(new File([blob],'sample-checkout.png',{type:'image/png'}));
  await runAnalysis();
});
$('download').addEventListener('click', () => {
  if (!report) return;
  const blob = new Blob([JSON.stringify(report,null,2)], {type:'application/json'});
  const url = URL.createObjectURL(blob), a = el('a');
  a.href = url; a.download = 'dark-pattern-report.json'; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

function openPattern(p) {
  const body = $('dialog-body'); body.replaceChildren();
  body.append(el('div','eyebrow',p.group), el('h2','',p.name), el('p','',p.description),
    el('p','','What to check · ' + p.advice), el('p','','Potential impact · ' + p.severity));
  if (p.capabilities) body.append(el('p','','Screenshot · ' + p.capabilities.screenshot),
    el('p','','Website · ' + p.capabilities.website));
  $('pattern-dialog').showModal();
}
function renderLibrary() {
  const query = $('search').value.trim().toLowerCase();
  const matches = catalog.filter(p => (filter === 'All' || p.group === filter) &&
    [p.name,p.group,p.description,p.advice].join(' ').toLowerCase().includes(query));
  $('library-list').replaceChildren();
  matches.forEach(p => {
    const button = el('button','pattern-card'); button.type = 'button';
    const copy = el('span'); copy.append(el('b','',p.name),el('small','',p.group));
    const icon = document.createElementNS('http://www.w3.org/2000/svg','svg');
    icon.setAttribute('class','icon');
    const use = document.createElementNS('http://www.w3.org/2000/svg','use');
    use.setAttribute('href','#i-arrow'); icon.append(use);
    button.append(copy, icon); button.addEventListener('click', () => openPattern(p));
    $('library-list').append(button);
  });
  if (!matches.length) $('library-list').append(el('p','','No matching patterns.'));
}
function renderFilters() {
  $('filters').replaceChildren();
  ['All', ...new Set(catalog.map(p => p.group))].forEach(group => {
    const b = el('button','filter' + (group === filter ? ' active' : ''),group);
    b.type = 'button'; b.setAttribute('aria-pressed',String(group === filter));
    b.addEventListener('click', () => { filter = group; renderFilters(); renderLibrary(); });
    $('filters').append(b);
  });
}
$('search').addEventListener('input', renderLibrary);
$('close-dialog').addEventListener('click', () => $('pattern-dialog').close());
fetch(apiUrl('/api/catalog')).then(r => r.json()).then(data => {
  catalog = data; renderFilters(); renderLibrary();
}).catch(() => { $('library-list').append(el('p','','The pattern library could not be loaded.')); });
const examples = [
  'A timer that resets can pressure you into buying before you compare prices.',
  'Shipping protection adds $4.99 unless you notice the checked box.',
  'The opt-out makes declining protection sound reckless.'
];
function inspectExample(index) {
  document.querySelectorAll('[data-demo]').forEach(button => {
    const active = button.dataset.demo === index;
    button.classList.toggle('hot', active);
    button.setAttribute('aria-pressed', String(active));
  });
  $('hint').textContent = examples[index] || 'Select a flag to inspect the pattern';
  $('reset-demo').hidden = index === null;
}
document.querySelectorAll('[data-demo]').forEach(button => {
  button.addEventListener('click', () => inspectExample(button.classList.contains('hot') ? null : button.dataset.demo));
});
$('reset-demo').onclick = () => inspectExample(null);
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let remaining = 299;
setInterval(() => {
  if (reduced.matches || document.hidden) return;
  remaining = remaining ? remaining - 1 : 299;
  $('timer').textContent = '0' + Math.floor(remaining / 60) + ':' + String(remaining % 60).padStart(2,'0');
},1000);
const paper = document.querySelector('.paper');
window.addEventListener('scroll', () => {
  paper.style.setProperty('--dy', reduced.matches ? '0px' : Math.min(scrollY * .035,14) + 'px');
},{passive:true});
const reveal = new IntersectionObserver(entries => {
  entries.forEach(({target,isIntersecting}) => {
    if (!isIntersecting) return;
    if (!reduced.matches) target.animate([{opacity:0,transform:'translateY(18px)'},{opacity:1,transform:'none'}],{duration:520,easing:'ease-out'});
    reveal.unobserve(target);
  });
});
document.querySelectorAll('.section-heading,.workspace,.section-intro,.steps article,.library-heading,.privacy-section').forEach(node => reveal.observe(node));
function switchMode(next) {
  if (busy) return;
  clearFile(); mode = next; qrMode = next === 'qr';
  document.querySelectorAll('[data-mode]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.mode === next)));
  $('url-form').hidden = next !== 'website';
  $('dropzone').hidden = next === 'website';
  $('sample').hidden = next !== 'screenshot';
  $('drop-title').textContent = next === 'qr' ? 'Drop your QR image here' : 'Drop your screenshot here';
  $('upload-label').textContent = next === 'qr' ? 'Upload QR Code' : 'Browse files';
  $('camera-start').hidden = next !== 'qr';
}
async function fetchWithTimeout(url, options = {}, timeoutMs = 90000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, {...options, signal:controller.signal});
  } catch (error) {
    if (controller.signal.aborted) throw new Error('The scanner stopped responding to a request. Check the app terminal and try again.');
    if (error instanceof TypeError) throw new Error('The scan server connection failed before it returned a report. This is not a “no patterns” result. Wait a moment and try again.');
    throw error;
  } finally { clearTimeout(timer); }
}
async function fetchJobStatus(url) {
  let lastError;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const response = await fetchWithTimeout(url, {}, 15000);
      if ([502, 503, 504].includes(response.status) && attempt < 2) {
        message(`Scan server is recovering; reconnecting (${attempt + 1}/2)…`);
        await new Promise(resolve => setTimeout(resolve, 1200 * (attempt + 1)));
        continue;
      }
      return response;
    } catch (error) {
      lastError = error;
      if (attempt === 2) break;
      message(`Scan connection interrupted; reconnecting (${attempt + 1}/2)…`);
      await new Promise(resolve => setTimeout(resolve, 1200 * (attempt + 1)));
    }
  }
  throw lastError || new Error('The scan server is unavailable. No result was produced. Try again shortly.');
}
function showJobProgress(data) {
  const detail = [];
  if (data.pages_scanned !== undefined) detail.push(`${data.pages_scanned}/${data.pages_discovered || 0} pages`);
  if (data.findings_found !== undefined) detail.push(`${data.findings_found} signals`);
  if (data.skipped_pages) detail.push(`${data.skipped_pages} skipped`);
  if (data.elapsed_seconds !== undefined) detail.push(`${Math.floor(data.elapsed_seconds)}s`);
  if (data.text_lines !== undefined) detail.push(`${data.text_lines} text lines`);
  message(data.stage + (detail.length ? ' · ' + detail.join(' · ') : ''));
}
async function pollJob(jobId, deadline) {
  const url = apiUrl('/api/jobs/' + encodeURIComponent(jobId));
  while (Date.now() < deadline) {
    const response = await fetchJobStatus(url);
    const data = await response.json();
    if (!response.ok || data.status === 'failed') throw new Error(data.error || 'Scan failed.');
    showJobProgress(data);
    if (data.status === 'complete') return data.report;
    await new Promise(resolve => setTimeout(resolve, 1500));
  }
  throw new Error('The scan exceeded its time limit. No complete report was returned.');
}
function waitForJob(jobId, deadline) {
  if (typeof EventSource === 'undefined') return pollJob(jobId, deadline);
  return new Promise((resolve, reject) => {
    const url = apiUrl('/api/jobs/' + encodeURIComponent(jobId) + '/events');
    const source = new EventSource(url);
    let errors = 0, done = false;
    const timer = setTimeout(() => finish(reject, new Error('The scan exceeded its time limit. No complete report was returned.')),
      Math.max(1000, deadline - Date.now()));
    function finish(callback, value) {
      if (done) return;
      done = true; clearTimeout(timer); source.close(); callback(value);
    }
    async function fallback() {
      try { finish(resolve, await pollJob(jobId, deadline)); }
      catch (error) { finish(reject, error); }
    }
    source.onopen = () => { errors = 0; };
    source.onmessage = event => {
      try {
        const data = JSON.parse(event.data);
        showJobProgress(data);
        if (data.status === 'failed') finish(reject, new Error(data.error || 'Scan failed.'));
        else if (data.status === 'complete') finish(resolve, data.report);
      } catch (error) {
        if (error instanceof SyntaxError) finish(reject, new Error('The scan returned an invalid progress update.'));
      }
    };
    source.onerror = () => {
      if (done) return;
      errors += 1;
      message('Progress connection interrupted; reconnecting…');
      if (errors >= 3) { source.close(); fallback(); }
    };
  });
}
document.querySelectorAll('[data-mode]').forEach(b => b.addEventListener('click', () => switchMode(b.dataset.mode)));
  $('website-cta').addEventListener('click', () => {
    switchMode('website');
    $('detector').scrollIntoView({behavior:'auto', block:'start'});
    $('url-input').focus({preventScroll:true});
  });
$('url-form').addEventListener('submit', async e => {
  e.preventDefault();
  if (busy) return;
  setBusy(true); $('results').hidden = true; report = null; message('Submitting URL for validation…');
  const scanDeadline = Date.now() + 5 * 60 * 1000;
  try {
    const response = await fetchWithTimeout(apiUrl('/api/url/scan'), {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({url:$('url-input').value.trim()})});
    const job = await response.json();
    if (!response.ok) throw new Error(job.error || 'Unable to start scan.');
    report = await waitForJob(job.job_id, scanDeadline);
    renderReport(report); message('Website report ready.'); return;
  } catch (err) { message(err.message || 'Could not reach the scanner.'); }
  finally { setBusy(false); }
});
$('save-report').addEventListener('click', async () => {
  if (!report?.report_id) return;
  $('save-report').disabled = true;
  try {
    const saved = JSON.parse(JSON.stringify(report));
    for (const page of saved.pages || []) delete page.image;
    delete saved.image;
    saved.qr_codes = [];
    const rows = readSavedReports().filter(row => row.id !== saved.report_id);
    rows.unshift({id:saved.report_id, scan_type:saved.scan_type || 'Scan', scan_date:saved.scan_date || new Date().toISOString(),
      risk:saved.overview?.risk || 'Inconclusive', report:saved});
    localStorage.setItem(SAVED_REPORTS_KEY, JSON.stringify(rows.slice(0, 10)));
    $('save-report').textContent = 'Saved in this browser'; loadHistory();
  } catch { $('save-report').disabled = false; message('Browser storage is full. Delete an older saved report and try again.'); }
});
async function loadHistory() {
  const list = $('history-list');
  try {
    const rows = readSavedReports(); list.replaceChildren();
    if (!rows.length) list.append(el('p','','No saved scans yet.'));
    rows.forEach(row => {
      const line = el('div','history-row');
      line.append(el('b','',row.scan_type), el('span','',new Date(row.scan_date).toLocaleString()), el('span','',row.risk));
      const open = el('button','browse','Open report');
      open.onclick = () => { report = row.report; renderReport(report, true); };
      const remove = el('button','subtle','Delete');
      remove.onclick = async () => {
        if (!confirm('Delete this saved report?')) return;
        try {
          localStorage.setItem(SAVED_REPORTS_KEY, JSON.stringify(readSavedReports().filter(item => item.id !== row.id)));
          loadHistory();
        } catch { message('Could not delete report.'); }
      };
      line.append(open, remove); list.append(line);
    });
  } catch { list.replaceChildren(el('p','','History could not be loaded.')); }
}
loadHistory();


