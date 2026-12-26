/* ==========================================================================
   Crop Solution Assistance — Shared Client Script (v4.1)
   - Bilingual EN | తెలుగు i18n persisted in localStorage
   - CSRF-aware fetch helper (NEVER stores auth tokens in localStorage!)
   - Mobile compact drawer
   - Non-blocking toast notifications
   - Local guest Analysis History drawer (localStorage)
   - Safe formatting & DOM helpers
   ========================================================================== */
(function () {
  'use strict';

  var STORAGE_LANG_KEY = 'csa_lang';
  var LEGACY_LANG_KEY = 'kisanai_lang';
  var STORAGE_HISTORY_KEY = 'kisanai_history_v1';
  var MAX_HISTORY_ITEMS = 25;

  var I18N = {
    en: {
      brand_name: 'Crop Solution Assistance',
      brand_tag: 'Agricultural Decision Support',
      nav_analyze: 'Analyze',
      nav_insights: 'Model Insights',
      nav_api: 'API Docs',
      nav_history: 'History',
      nav_dashboard: 'Dashboard',
      nav_farms: 'My Farms',
      nav_harvests: 'Harvests',
      nav_profile: 'Profile',
      nav_signin: 'Sign In',
      nav_signout: 'Sign Out',
      nav_menu: 'Menu',
      skip_to_content: 'Skip to main content',
      footer_note: 'Crop Solution Assistance provides decision-support screening only. Validate field treatments with a local agronomist or extension officer.',

      // Index page
      index_eyebrow: 'Honest Agronomic & ML Workspace',
      index_title: 'Crop Yield Forecast & Leaf Screening',
      index_desc: 'Enter your field conditions for an experimental Ridge Regression yield estimate on the 6 dataset-trained crops and soils, or run rule-based / AI-assisted leaf screening. Original dataset yield units are unverified and reported honestly.',
      pill_ml_scope: '6 ML-Trained Crops & Soils',
      pill_private_img: 'Private Ephemeral Image Handling',
      pill_bilingual: 'English & Telugu Advisory',

      weather_district_lbl: 'District Weather (Open-Meteo)',
      weather_gps_btn: 'Use GPS',
      weather_temp: 'Temperature',
      weather_humidity: 'Humidity',
      weather_rain_today: '24h Precip.',
      weather_source_live: 'Open-Meteo Live',
      weather_source_default: 'Fallback Default',
      weather_apply_btn: 'Fill Temp',

      demo_label: 'One-Click Demo Scenarios:',
      demo_ml: 'Supported ML Yield (Rice + Clay)',
      demo_screening: 'Unsupported Crop (Tomato + Red)',
      demo_baseline: 'Baseline Check (No Photo/Symptoms)',
      demo_symptom: 'Symptom Screening (Chilli + Black)',
      demo_weather: 'Weather Fallback Info',
      demo_reset: 'Reset Form',

      form_field_title: 'Field & Crop Parameters',
      form_field_sub: 'Categories trained on the 70k dataset produce validated ML forecasts. Other crops are clearly flagged as screening-only.',
      lbl_crop: 'Crop',
      lbl_soil: 'Soil Type',
      lbl_rainfall: 'Seasonal / Annual Rainfall',
      hint_rainfall: 'Supports decimals (e.g., 548.6 mm). Model dataset spans ~100–2000 mm.',
      lbl_temp: 'Average Temperature',
      hint_temp: 'Supports decimals (e.g., 28.4 °C). Click "Fill Temp" above to copy live weather.',
      lbl_soil_quality: 'Soil Quality Index (1–10)',
      lbl_acre: 'Farm Area',
      optgroup_ml_crops: 'ML-Supported (Trained CSV Crops)',
      optgroup_ext_crops: 'Extended Crops (Screening Only — No ML Yield)',
      optgroup_ml_soils: 'ML-Supported (Trained CSV Soils)',
      optgroup_ext_soils: 'Extended Soils (Screening Only — No ML Yield)',

      form_screening_title: 'Leaf Photo & Symptom Screening (Optional)',
      form_screening_sub: 'Photos are validated for MIME & magic bytes, re-encoded privately, and deleted immediately after screening.',
      drop_title: 'Drag & drop a leaf photo here, or click to browse',
      drop_hint: 'JPG, PNG, or WebP · Max 5 MB · Never stored publicly',
      remove_file: 'Remove',
      lbl_symptoms: 'Observed Symptoms (for rule-based screening)',
      symptoms_hint: 'Leave both photo and symptoms blank if you only need a yield forecast.',

      finance_toggle: 'Optional Financial Calculator Inputs (User-Supplied Only)',
      finance_note: 'No assumed market prices or fake costs are injected. Enter your actual local figures to compute Revenue, Net Profit, and Benefit-Cost Ratio (BCR).',
      lbl_price_kg: 'Expected Selling Price',
      lbl_cost_seed: 'Seed Cost',
      lbl_cost_labour: 'Labour Cost',
      lbl_cost_fert: 'Fertilizer & Inputs',
      lbl_cost_irr: 'Irrigation & Power',
      lbl_cost_other: 'Other Costs',

      btn_submit_analyze: 'Run Field Analysis',
      btn_submitting: 'Analyzing Field...',

      aside_honesty_title: 'What This Tool Validates',
      aside_honesty_1: 'Validated ML predictions run only for the 6 dataset crops (Barley, Cotton, Maize, Rice, Soybean, Wheat) and 6 soils (Chalky, Clay, Loam, Peaty, Sandy, Silt).',
      aside_honesty_2: 'Prediction intervals come from real empirical P10–P90 residuals measured on an independent 80/20 unseen holdout split.',
      aside_honesty_3: 'No fabricated confidence percentages, no auto-prescribed pesticides when no photo/symptom evidence exists, and no hardcoded market prices.',
      aside_scope_title: 'Dataset Scope Snapshot',
      aside_view_metrics: 'Inspect Live Holdout Metrics',

      // Result page
      res_eyebrow: 'Field Analysis Report',
      res_new_analysis: 'New Analysis',
      res_print: 'Print / PDF',
      res_save_history: 'Save to History',
      res_saved: 'Saved',
      res_field_summary: 'Field Summary & Input Sources',
      res_yield_title: 'Experimental Yield Estimate',
      res_yield_per_acre: 'Predicted Yield (per unit area)',
      res_total_yield: 'Scaled Total Estimate',
      res_holdout_interval: 'Calibration-Split Interval (P10–P90)',
      res_training_mean: 'Training Mean Ref.',
      res_unsupported_title: 'Unsupported Category — No ML Substitution',
      res_model_chart_title: 'Permutation Feature Importance',
      res_model_chart_sub: 'Measured on the untouched test split for the selected Ridge Regression pipeline.',
      res_screening_title: 'Crop Health Screening',
      res_screening_note: 'General Advisory & Next Steps',
      res_sim_title: 'Interactive Scenario Simulator',
      res_sim_sub: 'Adjust rainfall, temperature, soil quality, or acreage to query the live POST /api/predict model.',
      res_sim_disabled: 'Live ML simulation is disabled because this crop/soil category is outside the trained dataset.',
      res_fin_title: 'Editable Financial Calculator',
      res_fin_sub: 'Adjust selling price and cost components to compute Revenue, Total Cost, Net Profit, and BCR in real time.',
      res_audio_title: 'On-Demand Audio Advisory',
      res_audio_sub: 'Generated only when requested (no auto-play). Falls back to browser speech synthesis if server TTS is unavailable.',
      res_audio_te: 'Play Telugu',
      res_audio_en: 'Play English',
      res_audio_stop: 'Stop',
      res_no_interval: 'Not available for this run',

      // History drawer
      hist_title: 'Local Analysis History',
      hist_empty: 'No saved analyses yet. Run an analysis and click "Save to History" to compare runs locally in your browser.',
      hist_clear: 'Clear All',
      hist_privacy: 'Stored locally in your browser only.',

      // Methodology
      meth_eyebrow: 'Independent Holdout Evaluation',
      meth_title: 'Model Insights & Data Audit',
      meth_desc: 'Transparent live audit of the 70k crop yield dataset, independent 80/20 holdout benchmark across models, screening architecture, security controls, and known limitations.',

      // API docs
      api_eyebrow: 'Developer Integration',
      api_title: 'REST API Documentation',
      api_desc: 'Programmatic JSON endpoints with strict validation, honest unsupported-category payloads, and live interactive checks.',
      api_run_check: 'Run Live Check',

      // Error
      err_back_home: 'Back to Analyzer',
      err_view_docs: 'View API Docs'
    },
    te: {
      brand_name: 'పంట పరిష్కార సహాయకుడు',
      brand_tag: 'వ్యవసాయ నిర్ణయ సహాయ వేదిక',
      nav_analyze: 'విశ్లేషణ',
      nav_insights: 'మోడల్ వివరాలు',
      nav_api: 'API డాక్స్',
      nav_history: 'చరిత్ర',
      nav_dashboard: 'డ్యాష్‌బోర్డ్',
      nav_farms: 'నా పొలాలు',
      nav_harvests: 'పంట కోతలు',
      nav_profile: 'ప్రొఫైల్',
      nav_signin: 'సైన్ ఇన్',
      nav_signout: 'సైన్ అవుట్',
      nav_menu: 'మెనూ',
      skip_to_content: 'ప్రధాన విషయానికి వెళ్లండి',
      footer_note: 'పంట పరిష్కార సహాయకుడు నిర్ణయ సహాయక స్క్రీనింగ్ మాత్రమే అందిస్తుంది. ఏదైనా చికిత్సకు ముందు స్థానిక వ్యవసాయ అధికారిని సంప్రదించండి.',

      index_eyebrow: 'నిజాయితీ ఆధారిత ML & వ్యవసాయ వేదిక',
      index_title: 'పంట దిగుబడి అంచనా & ఆకు స్క్రీనింగ్',
      index_desc: '6 డేటాసెట్ పంటలు మరియు నేలలకు ప్రయోగాత్మక Ridge Regression దిగుబడి అంచనాను పొందండి. మూల డేటాసెట్ దిగుబడి యూనిట్లు ధృవీకరించబడలేదు.',
      pill_ml_scope: '6 ML శిక్షణ పొందిన పంటలు & నేలలు',
      pill_private_img: 'సురక్షిత తాత్కాలిక ఫోటో ప్రాసెసింగ్',
      pill_bilingual: 'తెలుగు & ఇంగ్లీష్ సూచనలు',

      weather_district_lbl: 'జిల్లా వాతావరణం (Open-Meteo)',
      weather_gps_btn: 'GPS వాడండి',
      weather_temp: 'ఉష్ణోగ్రత',
      weather_humidity: 'తేమ',
      weather_rain_today: '24గంటల వర్షపాతం',
      weather_source_live: 'Open-Meteo లైవ్',
      weather_source_default: 'డిఫాల్ట్ విలువ',
      weather_apply_btn: 'ఉష్ణోగ్రత నింపు',

      demo_label: 'ఒక-క్లిక్ డెమో:',
      demo_ml: 'ML దిగుబడి (వరి + బంకమట్టి)',
      demo_screening: 'మద్దతు లేని పంట (టమాటా + ఎర్ర నేల)',
      demo_baseline: 'బేస్‌లైన్ తనిఖీ (ఫోటో/లక్షణాలు లేవు)',
      demo_symptom: 'లక్షణాల స్క్రీనింగ్ (మిరప + నల్ల నేల)',
      demo_weather: 'వాతావరణ ఫాల్‌బ్యాక్ వివరాలు',
      demo_reset: 'ఫారమ్ రీసెట్',

      form_field_title: 'పొలం & పంట వివరాలు',
      form_field_sub: '70k డేటాసెట్‌లో శిక్షణ పొందిన వర్గాలకు మాత్రమే నిజమైన ML దిగుబడి అంచనాలు లభిస్తాయి.',
      lbl_crop: 'పంట',
      lbl_soil: 'నేల రకం',
      lbl_rainfall: 'సీజనల్ / వార్షిక వర్షపాతం',
      hint_rainfall: 'దశాంశ విలువలు సపోర్ట్ చేయబడతాయి (ఉదా: 548.6 mm).',
      lbl_temp: 'సగటు ఉష్ణోగ్రత',
      hint_temp: 'దశాంశ విలువలు సపోర్ట్ చేయబడతాయి (ఉదా: 28.4 °C).',
      lbl_soil_quality: 'నేల నాణ్యత సూచిక (1–10)',
      lbl_acre: 'పొలం విస్తీర్ణం',
      optgroup_ml_crops: 'ML-మద్దతు ఉన్న పంటలు (CSV శిక్షణ)',
      optgroup_ext_crops: 'అదనపు పంటలు (స్క్రీనింగ్ మాత్రమే — ML దిగుబడి లేదు)',
      optgroup_ml_soils: 'ML-మద్దతు ఉన్న నేలలు (CSV శిక్షణ)',
      optgroup_ext_soils: 'అదనపు నేలలు (స్క్రీనింగ్ మాత్రమే — ML దిగుబడి లేదు)',

      form_screening_title: 'ఆకు ఫోటో & లక్షణాల స్క్రీనింగ్ (ఐచ్ఛికం)',
      form_screening_sub: 'ఫోటోలు MIME మరియు magic bytes తనిఖీ చేసి, స్క్రీనింగ్ తర్వాత వెంటనే తొలగించబడతాయి.',
      drop_title: 'ఆకు ఫోటోను ఇక్కడ డ్రాగ్ చేయండి లేదా క్లిక్ చేసి ఎంచుకోండి',
      drop_hint: 'JPG, PNG, WebP · గరిష్టంగా 5 MB · పబ్లిక్‌గా సేవ్ చేయబడదు',
      remove_file: 'తొలగించు',
      lbl_symptoms: 'కనిపించే లక్షణాలు (రూల్ ఆధారిత స్క్రీనింగ్)',
      symptoms_hint: 'కేవలం దిగుబడి అంచనా కావాలంటే ఫోటో మరియు లక్షణాలను ఖాళీగా వదలండి.',

      finance_toggle: 'ఐచ్ఛిక ఆర్థిక గణన వివరాలు (మీరు నమోదు చేసినవే)',
      finance_note: 'మేము ఎటువంటి నకిలీ మార్కెట్ ధరలు లేదా ఖర్చులను ఊహించము. ఆదాయం, నికర లాభం మరియు BCR లెక్కించడానికి మీ స్థానిక విలువలను నమోదు చేయండి.',
      lbl_price_kg: 'అంచనా అమ్మకపు ధర',
      lbl_cost_seed: 'విత్తన ఖర్చు',
      lbl_cost_labour: 'కూలీ ఖర్చు',
      lbl_cost_fert: 'ఎరువులు & మందులు',
      lbl_cost_irr: 'నీటిపారుదల & విద్యుత్',
      lbl_cost_other: 'ఇతర ఖర్చులు',

      btn_submit_analyze: 'పొలం విశ్లేషణ ప్రారంభించు',
      btn_submitting: 'విశ్లేషణ జరుగుతోంది...',

      aside_honesty_title: 'ఈ వేదిక ఏమి ధృవీకరిస్తుంది',
      aside_honesty_1: '6 డేటాసెట్ పంటలకు (బార్లీ, పత్తి, మొక్కజొన్న, వరి, సోయాబీన్, గోధుమ) మరియు 6 నేలలకు మాత్రమే ML అంచనాలు అమలవుతాయి.',
      aside_honesty_2: 'అంచనా పరిధి స్వతంత్ర 80/20 holdout స్ప్లిట్‌లోని నిజమైన P10–P90 అవశేషాల నుండి వస్తుంది.',
      aside_honesty_3: 'నకిలీ విశ్వాస శాతాలు, ఆధారాలు లేని పురుగుమందుల సూచనలు మరియు ఊహించిన ధరలు ఉండవు.',
      aside_scope_title: 'డేటాసెట్ పరిధి సారాంశం',
      aside_view_metrics: 'లైవ్ Holdout కొలతలు చూడండి',

      res_eyebrow: 'పొలం విశ్లేషణ నివేదిక',
      res_new_analysis: 'కొత్త విశ్లేషణ',
      res_print: 'ప్రింట్ / PDF',
      res_save_history: 'చరిత్రలో సేవ్ చేయి',
      res_saved: 'సేవ్ చేయబడింది',
      res_field_summary: 'పొలం సారాంశం & ఇన్‌పుట్ మూలాలు',
      res_yield_title: 'ప్రయోగాత్మక దిగుబడి అంచనా',
      res_yield_per_acre: 'అంచనా దిగుబడి (యూనిట్ విస్తీర్ణానికి)',
      res_total_yield: 'మొత్తం స్కేల్ చేసిన అంచనా',
      res_holdout_interval: 'కాలిబ్రేషన్ పరిధి (P10–P90)',
      res_training_mean: 'శిక్షణ సగటు రిఫరెన్స్',
      res_unsupported_title: 'మద్దతు లేని వర్గం — ML ప్రత్యామ్నాయం లేదు',
      res_model_chart_title: 'పర్ముటేషన్ ఫీచర్ ప్రాముఖ్యత',
      res_model_chart_sub: 'ఎంపిక చేసిన Ridge Regression మోడల్ పరీక్ష ఫలితాల నుండి.',
      res_screening_title: 'పంట ఆరోగ్య స్క్రీనింగ్',
      res_screening_note: 'సాధారణ సలహా & తదుపరి చర్యలు',
      res_sim_title: 'ఇంటరాక్టివ్ దృశ్య సిమ్యులేటర్',
      res_sim_sub: 'వర్షపాతం, ఉష్ణోగ్రత, నేల నాణ్యత లేదా విస్తీర్ణం మార్చి లైవ్ POST /api/predict ఫలితాన్ని చూడండి.',
      res_sim_disabled: 'ఈ పంట/నేల శిక్షణ డేటాసెట్‌లో లేనందున లైవ్ ML సిమ్యులేషన్ అందుబాటులో లేదు.',
      res_fin_title: 'సవరించదగిన ఆర్థిక గణన',
      res_fin_sub: 'అమ్మకపు ధర మరియు ఖర్చులను మార్చి ఆదాయం, మొత్తం ఖర్చు, నికర లాభం మరియు BCR ను వెంటనే లెక్కించండి.',
      res_audio_title: 'ఆన్-డిమాండ్ ఆడియో సలహా',
      res_audio_sub: 'మీరు క్లిక్ చేసినప్పుడు మాత్రమే ప్లే అవుతుంది. సర్వర్ TTS అందుబాటులో లేకపోతే బ్రౌజర్ స్పీచ్ వాడుతుంది.',
      res_audio_te: 'తెలుగులో వినండి',
      res_audio_en: 'ఇంగ్లీష్‌లో వినండి',
      res_audio_stop: 'ఆపండి',
      res_no_interval: 'ఈ విశ్లేషణకు అందుబాటులో లేదు',

      hist_title: 'స్థానిక విశ్లేషణ చరిత్ర',
      hist_empty: 'ఇంకా సేవ్ చేసిన విశ్లేషణలు లేవు. విశ్లేషణ పూర్తయ్యాక "చరిత్రలో సేవ్ చేయి" క్లిక్ చేయండి.',
      hist_clear: 'అన్నీ తొలగించు',
      hist_privacy: 'మీ బ్రౌజర్‌లో మాత్రమే స్థానికంగా నిల్వ చేయబడుతుంది.',

      meth_eyebrow: 'స్వతంత్ర Holdout మూల్యాంకనం',
      meth_title: 'మోడల్ వివరాలు & డేటా ఆడిట్',
      meth_desc: '70k పంట దిగుబడి డేటాసెట్ యొక్క పారదర్శక ఆడిట్, స్వతంత్ర 80/20 holdout పోలిక, స్క్రీనింగ్ నిర్మాణం మరియు భద్రతా తనిఖీలు.',

      api_eyebrow: 'డెవలపర్ ఇంటిగ్రేషన్',
      api_title: 'REST API డాక్యుమెంటేషన్',
      api_desc: 'కఠినమైన ధృవీకరణ, నిజాయితీ ఆధారిత JSON ఫలితాలు మరియు లైవ్ API తనిఖీ బటన్లు.',
      api_run_check: 'లైవ్ తనిఖీ చేయండి',

      err_back_home: 'విశ్లేషణకు తిరిగి వెళ్ళండి',
      err_view_docs: 'API డాక్స్ చూడండి'
    }
  };

  function getLang() {
    try {
      var saved = localStorage.getItem(STORAGE_LANG_KEY) || localStorage.getItem(LEGACY_LANG_KEY);
      if (saved === 'te' || saved === 'en') return saved;
    } catch (e) { /* ignore */ }
    return 'en';
  }

  function getCsrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? (meta.getAttribute('content') || '') : '';
  }

  function apiV1Fetch(url, options) {
    var opts = Object.assign({ credentials: 'same-origin' }, options || {});
    var method = (opts.method || 'GET').toUpperCase();
    var headers = Object.assign({ 'Accept': 'application/json' }, opts.headers || {});
    if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    if (method === 'POST' || method === 'PATCH' || method === 'PUT' || method === 'DELETE') {
      var token = getCsrfToken();
      if (token) headers['X-CSRF-Token'] = token;
    }
    opts.headers = headers;
    return fetch(url, opts).then(function (resp) {
      return resp.text().then(function (raw) {
        var data = null;
        try { data = raw ? JSON.parse(raw) : {}; } catch (e) { data = { error: raw }; }
        return { ok: resp.ok, status: resp.status, data: data, headers: resp.headers };
      });
    });
  }

  function applyLanguage(lang) {
    var safeLang = lang === 'te' ? 'te' : 'en';
    try {
      localStorage.setItem(STORAGE_LANG_KEY, safeLang);
    } catch (e) { /* ignore */ }

    document.documentElement.setAttribute('lang', safeLang);

    var dict = I18N[safeLang] || I18N.en;
    document.querySelectorAll('[data-i18n]').forEach(function (el) {
      var key = el.getAttribute('data-i18n');
      if (key && dict[key]) {
        el.textContent = dict[key];
      }
    });

    document.querySelectorAll('[data-i18n-placeholder]').forEach(function (el) {
      var key = el.getAttribute('data-i18n-placeholder');
      if (key && dict[key]) {
        el.setAttribute('placeholder', dict[key]);
      }
    });

    document.querySelectorAll('.lang-btn').forEach(function (btn) {
      var active = btn.getAttribute('data-lang') === safeLang;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });

    document.querySelectorAll('[data-label-en][data-label-te]').forEach(function (el) {
      el.textContent = safeLang === 'te'
        ? el.getAttribute('data-label-te')
        : el.getAttribute('data-label-en');
    });

    window.dispatchEvent(new CustomEvent('kisanai:langchange', { detail: { lang: safeLang } }));
  }

  function showToast(message, type, durationMs) {
    var container = document.getElementById('toastContainer');
    if (!container) return;
    var toast = document.createElement('div');
    toast.className = 'toast ' + (type || 'info');
    toast.setAttribute('role', type === 'error' ? 'alert' : 'status');

    var msgSpan = document.createElement('span');
    msgSpan.textContent = String(message || '');

    var closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'toast-close';
    closeBtn.setAttribute('aria-label', 'Dismiss notification');
    closeBtn.textContent = '×';
    closeBtn.addEventListener('click', function () {
      toast.remove();
    });

    toast.appendChild(msgSpan);
    toast.appendChild(closeBtn);
    container.appendChild(toast);

    var ms = typeof durationMs === 'number' ? durationMs : 4200;
    if (ms > 0) {
      window.setTimeout(function () {
        if (toast.parentNode) toast.remove();
      }, ms);
    }
  }

  function formatNumber(value, decimals) {
    var num = Number(value);
    if (!Number.isFinite(num)) return '—';
    return num.toLocaleString('en-IN', {
      minimumFractionDigits: decimals || 0,
      maximumFractionDigits: decimals || 0
    });
  }

  function formatINR(value) {
    var num = Number(value);
    if (!Number.isFinite(num)) return '—';
    var sign = num < 0 ? '-' : '';
    return sign + '₹' + Math.abs(num).toLocaleString('en-IN', {
      minimumFractionDigits: 0,
      maximumFractionDigits: 0
    });
  }

  function convertYieldUnit(kgValue, unit) {
    var kg = Number(kgValue);
    if (!Number.isFinite(kg)) return { value: null, label: unit };
    if (unit === 'quintal') return { value: kg / 100, label: 'q' };
    if (unit === 'tonne') return { value: kg / 1000, label: 't' };
    return { value: kg, label: 'kg' };
  }

  // Local Analysis History Helpers
  function loadHistory() {
    try {
      var raw = localStorage.getItem(STORAGE_HISTORY_KEY);
      if (!raw) return [];
      var parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch (e) {
      return [];
    }
  }

  function saveHistoryList(items) {
    try {
      localStorage.setItem(STORAGE_HISTORY_KEY, JSON.stringify(items.slice(0, MAX_HISTORY_ITEMS)));
    } catch (e) { /* quota ignore */ }
    updateHistoryBadge();
  }

  function addHistoryEntry(entry) {
    var items = loadHistory();
    var item = Object.assign({
      id: 'run_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6),
      saved_at: new Date().toISOString()
    }, entry);
    items.unshift(item);
    saveHistoryList(items);
    renderHistoryDrawer();
    return item;
  }

  function removeHistoryEntry(id) {
    var items = loadHistory().filter(function (x) { return x.id !== id; });
    saveHistoryList(items);
    renderHistoryDrawer();
  }

  function clearHistory() {
    saveHistoryList([]);
    renderHistoryDrawer();
  }

  function updateHistoryBadge() {
    var count = loadHistory().length;
    document.querySelectorAll('.history-count-badge').forEach(function (badge) {
      badge.textContent = String(count);
      badge.hidden = count === 0;
    });
  }

  function renderHistoryDrawer() {
    var body = document.getElementById('historyDrawerBody');
    if (!body) return;
    body.textContent = '';

    var items = loadHistory();
    var dict = I18N[getLang()] || I18N.en;
    if (!items.length) {
      var empty = document.createElement('p');
      empty.className = 'form-hint';
      empty.style.margin = '24px 0';
      empty.style.textAlign = 'center';
      empty.textContent = dict.hist_empty;
      body.appendChild(empty);
      return;
    }

    items.forEach(function (item) {
      var card = document.createElement('div');
      card.className = 'history-item';

      var top = document.createElement('div');
      top.className = 'history-item-top';

      var title = document.createElement('strong');
      title.textContent = (item.crop_label || item.crop || 'Crop') + ' · ' + (item.soil_label || item.soil || 'Soil');

      var badge = document.createElement('span');
      var isMl = item.mode === 'ml_model';
      badge.className = 'badge ' + (isMl ? 'badge-green' : 'badge-amber');
      badge.textContent = isMl ? 'ML' : 'Screening Only';

      top.appendChild(title);
      top.appendChild(badge);
      card.appendChild(top);

      var metrics = document.createElement('div');
      metrics.style.fontSize = '0.82rem';
      metrics.style.color = 'var(--color-text-secondary)';
      var unitLbl = item.units_verified ? 'kg' : 'units (unverified)';
      if (isMl && Number.isFinite(Number(item.total_yield_kg))) {
        metrics.textContent =
          formatNumber(item.yield_per_acre_kg, 0) + ' ' + unitLbl + ' · Total ' +
          formatNumber(item.total_yield_kg, 0) + ' (' + (item.acre || '?') + 'x)';
      } else {
        metrics.textContent = 'No ML yield produced (unsupported category)';
      }
      card.appendChild(metrics);

      var meta = document.createElement('div');
      meta.style.fontSize = '0.76rem';
      meta.style.color = 'var(--color-text-muted)';
      var dateStr = '';
      try {
        dateStr = new Date(item.saved_at).toLocaleString();
      } catch (e) { dateStr = ''; }
      meta.textContent =
        'Rain ' + (item.rainfall ?? '—') + ' mm · Temp ' + (item.temperature ?? '—') + ' °C · ' + dateStr;
      card.appendChild(meta);

      var actions = document.createElement('div');
      actions.style.display = 'flex';
      actions.style.justifyContent = 'space-between';
      actions.style.alignItems = 'center';
      actions.style.marginTop = '4px';

      var statusSpan = document.createElement('span');
      statusSpan.style.fontSize = '0.75rem';
      statusSpan.style.color = 'var(--color-text-muted)';
      statusSpan.textContent = 'Screening: ' + (item.disease_label || 'Not Assessed');

      var delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'btn btn-ghost btn-sm';
      delBtn.style.color = 'var(--color-red)';
      delBtn.textContent = 'Remove';
      delBtn.addEventListener('click', function () {
        removeHistoryEntry(item.id);
      });

      actions.appendChild(statusSpan);
      actions.appendChild(delBtn);
      card.appendChild(actions);

      body.appendChild(card);
    });
  }

  function setDrawerOpen(drawerId, backdropId, open) {
    var drawer = document.getElementById(drawerId);
    var backdrop = document.getElementById(backdropId);
    if (drawer) {
      drawer.classList.toggle('open', open);
      drawer.setAttribute('aria-hidden', open ? 'false' : 'true');
    }
    if (backdrop) {
      backdrop.classList.toggle('open', open);
    }
  }

  function init() {
    // Apply persisted language
    applyLanguage(getLang());
    updateHistoryBadge();
    renderHistoryDrawer();

    // Language toggle buttons
    document.querySelectorAll('.lang-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        applyLanguage(btn.getAttribute('data-lang'));
      });
    });

    // Mobile drawer
    var mobileMenuBtn = document.getElementById('mobileMenuBtn');
    var mobileDrawerClose = document.getElementById('mobileDrawerClose');
    var mobileBackdrop = document.getElementById('mobileDrawerBackdrop');
    if (mobileMenuBtn) {
      mobileMenuBtn.addEventListener('click', function () {
        setDrawerOpen('mobileDrawer', 'mobileDrawerBackdrop', true);
        mobileMenuBtn.setAttribute('aria-expanded', 'true');
      });
    }
    function closeMobile() {
      setDrawerOpen('mobileDrawer', 'mobileDrawerBackdrop', false);
      if (mobileMenuBtn) mobileMenuBtn.setAttribute('aria-expanded', 'false');
    }
    if (mobileDrawerClose) mobileDrawerClose.addEventListener('click', closeMobile);
    if (mobileBackdrop) mobileBackdrop.addEventListener('click', closeMobile);

    // History drawer
    var histClose = document.getElementById('historyDrawerClose');
    var histBackdrop = document.getElementById('historyDrawerBackdrop');
    var histClear = document.getElementById('historyClearBtn');
    document.querySelectorAll('[data-open-history]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        closeMobile();
        renderHistoryDrawer();
        setDrawerOpen('historyDrawer', 'historyDrawerBackdrop', true);
      });
    });
    function closeHistory() {
      setDrawerOpen('historyDrawer', 'historyDrawerBackdrop', false);
    }
    if (histClose) histClose.addEventListener('click', closeHistory);
    if (histBackdrop) histBackdrop.addEventListener('click', closeHistory);
    if (histClear) {
      histClear.addEventListener('click', function () {
        clearHistory();
        showToast('Local history cleared.', 'info');
      });
    }

    // Close drawers on Escape
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        closeMobile();
        closeHistory();
      }
    });
  }

  // Expose safe global namespace (and alias KisanAI for backward compat)
  var api = {
    getLang: getLang,
    applyLanguage: applyLanguage,
    getCsrfToken: getCsrfToken,
    apiV1Fetch: apiV1Fetch,
    t: function (key) {
      var dict = I18N[getLang()] || I18N.en;
      return dict[key] || I18N.en[key] || key;
    },
    showToast: showToast,
    formatNumber: formatNumber,
    formatINR: formatINR,
    convertYieldUnit: convertYieldUnit,
    loadHistory: loadHistory,
    addHistoryEntry: addHistoryEntry,
    clearHistory: clearHistory
  };
  window.CropAssist = api;
  window.KisanAI = api;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
