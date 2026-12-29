/* The search worker patch, injected by scripts/search/patch_worker.py at five
 * anchors (see ANCHORS there; each must occur exactly once in the bundle):
 *   definitions    - this chunk lands here, so everything below is in scope for
 *                    the plugin list
 *   capture-plugin - first plugin: sees the raw query before expansion/fuzzy
 *   infix-plugin   - after the prefix and fuzzy plugins, before the index plugin:
 *                    it merges its matches into the same query values, so no hit
 *                    the engine already found is lost
 *   order-plugin   - after the engine's sort, before pagination cuts the page
 *   hl-narrow      - last plugin: sees the final highlight ranges
 *
 * What it does: a query that lands inside a word (raft in EngineerCraft) becomes
 * a real match, ranked exact > prefix > infix > spelling-correction, and the
 * highlight is moved onto exactly the characters that were typed.
 *
 * W, j, M, Pt, ut, at are the shipped bundle's own module-scope declarations
 * (each verified present, exactly once, by the anchor audit's post-patch check).
 * Every catch records to self.__tierErrors: scripts/search/guard_search_order.mjs
 * asserts that global stays empty, so a runtime error cannot degrade to unpatched
 * behaviour behind a swallowed catch.
 */

/* ---- raw query capture (unchanged from the repo tier patch) ---- */
var __tierInput=null;
function __tierCapture(){return S({name:"tier-capture",onTextQuery(t){__tierInput="string"==typeof t.input?t.input:null}})}

/* ---- field weight helper (unchanged) ---- */
function __tierWeight(t,r){for(var e=0;e<t.length;e++)if(t[e].name===r){var l=t[e].meta;return l&&null!=l.weight?l.weight:1}return 1}

/* ---- swallowed-error recorder: shared by tier + infix, same global the
 *      repo guard (guard_search_order.mjs) asserts on ---- */
function __tierRecord(t){try{(self.__tierErrors||(self.__tierErrors=[])).push(String(t&&t.message||t))}catch(t){}}

/* ---- infix: dictionary scan at query time ---- */
var __infixTerms=null,__infixMaxLen=0;
/* work cap: the scan is O(dictionary) per query word, so bound the number of
   words a single query can send us over (a 200-word query is not a keystroke) */
var __infixWordCap=8;
var __infixIds=null,__expIds=null,__fuzIds=null;
var __infixStats={scans:0,terms:0,added:0,narrowed:0,narrowSkip:0,ambiguous:0,scanMs:0,storeMs:0,capped:0};
var __infixScans=0;
function __infixReset(){__infixIds=null;__expIds=null;__fuzIds=null;__infixScans=0}
function __infixOf(){return S({name:"infix",
/* the dictionary is indexed by TERM ID, so slot i must hold term i even if some
   term value is not a string - push() would shift every later id and the scan
   would then match and mark the wrong terms in silence */
onTextStore(t){try{var a=new Array(t.terms.length),m=0;var t0=Date.now();
  for(var i=0;i<t.terms.length;i++){var v=t.terms[i].value;if("string"!=typeof v)continue;a[i]=v;if(v.length>m)m=v.length}
  __infixTerms=a;__infixMaxLen=m;__infixStats.storeMs+=Date.now()-t0;
  self.__infixStats=__infixStats;self.__infixDictSize=a.length;self.__infixDict=a}catch(t){__tierRecord(t)}},
onTextQuery(t,r,e){try{
  if(typeof t.input=="string"||!at(t.input))return;
  var terms=__infixTerms;if(!terms)return;
  /* the ids the scan produces are positions in that dictionary: if the engine's
     term table is not the same length, the ids mean nothing - say so loudly and
     do not match on them */
  if(r.terms&&r.terms.length!==terms.length){
    __tierRecord(new Error("infix dictionary holds "+terms.length+" term slots but the query term table has "+r.terms.length+" - term ids no longer line up, skipping infix matching"));
    return}
  __infixReset();
  var raw=__tierInput;if("string"!=typeof raw)return;
  ut(t.input,function(n){
    var o=n.value,u=n.range;
    if(!u||"number"!=typeof u.start||"number"!=typeof u.end)return;
    var w=Pt(raw.slice(u.start,u.end));
    if(!w||w.length<2||w.length>__infixMaxLen)return;
    /* remember where the existing term ids came from, for the tier sort */
    if(o instanceof W){if(!__expIds)__expIds=new Set();o.data.forEach(function(g){for(var k=g.start;k<g.end;k++)__expIds.add(k)})}
    else if(o instanceof j){if(!__fuzIds)__fuzIds=new Set();o.forEach(function(id){__fuzIds.add(id)})}
    else if("string"!=typeof o)return;
    /* enumerate every dictionary term that CONTAINS the word */
    if(__infixScans>=__infixWordCap){__infixStats.capped++;return}
    __infixScans++;
    var found=null,t0=Date.now();__infixStats.scans++;__infixStats.terms+=terms.length;
    for(var k=0;k<terms.length;k++){var s=terms[k];if(typeof s!="string")continue;if(s.length>=w.length&&s.indexOf(w)>-1)(found||(found=[])).push(k)}
    __infixStats.scanMs+=Date.now()-t0;
    if(!found)return;
    /* merge prefix/fuzzy ids (kept, so no hit is lost) with the new infix ids */
    var have=new Set,v=new j(M());
    if(o instanceof W)o.data.forEach(function(g){for(var k2=g.start;k2<g.end;k2++){have.add(k2);v.add(k2,g.value||1)}});
    else if(o instanceof j)o.forEach(function(id,val){have.add(id);v.add(id,val)});
    var fresh=0;
    for(var f=0;f<found.length;f++){var id=found[f];
      /* an interior hit counts as infix even when fuzzy already found the same word:
         the tier sort and the highlight narrowing both key off __infixIds */
      (__infixIds||(__infixIds=new Set())).add(id);
      if(have.has(id))continue;have.add(id);v.add(id,1);fresh++;__infixStats.added++}
    if(!__infixIds||!__infixIds.size)return;
    if(fresh)n.value=v})}catch(t){__tierRecord(t)}}})}

/* ---- tier sort v2: exact > prefix > infix > fuzzy > other > body-only ---- */
function __tierOf2(t,r,e,l,n){var a=t.value&&t.value.text;if(!a||"function"!=typeof a.forEach)return-1;var c=4;
  a.forEach(function(tok,id){if(r.has(id))c=0;else if(e&&e.has(id)&&c>1)c=1;else if(l&&l.has(id)&&c>2)c=2;else if(n&&n.has(id)&&c>3)c=3;else if(c>3)c=3});
  return c}
function __tierApply(t,r,e){var l=t.query&&t.query.values,n=t.items;if(!l||!n)return;
  var i=new Set,a=__tierInput;
  for(var c=0;c<l.length;c++){var h=l[c],u=h.range;
    if("string"!=typeof a||!u||"number"!=typeof u.start||"number"!=typeof u.end)continue;
    var d=a.slice(u.start,u.end);if(!d.length)continue;
    var f=r.index&&"function"==typeof r.index.get?r.index.get(Pt(d)):void 0;
    if(null==f)continue;i.add(f)}
  var ex=__expIds,ix=__infixIds,fz=__fuzIds;
  var o=i.size>0||(ix&&ix.size>0),g=e&&e.fields?e.fields:[];
  for(var p=0;p<n.length;p++){var v=n[p].matches||[],m=5;
    if(o){m=4;var b=-1,hp=false;
      for(var y=0;y<v.length;y++){var w=__tierOf2(v[y],i,ex,ix,fz);if(w<0)continue;
        if("title"===v[y].field||"path"===v[y].field)hp=true;
        var _=__tierWeight(g,v[y].field);b<_?(b=_,m=w):_===b&&w<m&&(m=w)}
      b<0&&(m=0);if(!hp)m=5}
    n[p].__tier=m}
  n.sort(function(t,r){return t.__tier-r.__tier});
  for(var k=0;k<n.length;k++)delete n[k].__tier}
function __tierOrder(){return S({name:"tier-order",onTextResult(t,r,e){try{__tierApply(t,r,e)}catch(t){__tierRecord(t)}}})}

/* ---- highlight: put the mark on the characters that were typed.
 *      Runs AFTER the shipped highlight plugin and after the bundle's own
 *      range-weight mapping, and it RECOMPUTES the mark from scratch rather than
 *      trusting it. Two reasons:
 *      - an interior match must be marked on the typed characters, not the word;
 *      - the infix stage makes one term reachable from two query words ("exit"
 *        and "supercruise" both reach "supercruiseexit"), and the shipped
 *        attribution then tags the range with whichever query value it reaches
 *        first, so the mark length can come from the wrong word ("Supercruise"
 *        marked as "Supe" because "exit" is 4 characters).
 *      A range covers exactly one term (the shipped highlight builds it from the
 *      term's character span), so the term says which word produced the range and
 *      where inside the term that word sits. The word is chosen by length, then
 *      by its offset in the term, then by query order - never by offset alone, so
 *      two words at the same offset cannot overwrite each other.
 *
 *      But the worker's result carries no field text, so a range cannot be read
 *      back to check which term it spells: the only evidence is the term ids on
 *      the match. So a range is re-pinned only when EVERY term on that match that
 *      is long enough to be the one it covers agrees on the mark. `module buy` on
 *      ModuleBuyAndStore/ is the case this guards: the range over "BuyAnd" is 6
 *      characters, and the match also holds the term "module", 6 characters -
 *      taking the term by length alone re-pinned "Buy" to "BuyAnd". With two
 *      candidate terms disagreeing, the shipped mark is left exactly as it was. ---- */
function __queryWords(s){var out=[],re=/[\p{L}\p{N}]+/gu,m;
  while((m=re.exec(s))){var w=Pt(m[0]);if(w.length>1&&out.indexOf(w)<0)out.push(w)}
  return out}
function __hlNarrow(){return S({name:"hl-narrow",onTextResult(t,r,e){try{
  if(!__infixIds||!__infixIds.size)return;
  var terms=r.terms;if(!terms)return;
  var n=t.items;if(!n)return;
  var raw=__tierInput;if("string"!=typeof raw)return;
  var words=__queryWords(raw);if(!words.length)return;
  for(var p=0;p<n.length;p++){var ms=n[p].matches||[];
    for(var y=0;y<ms.length;y++){var mm=ms[y];
      if("title"!==mm.field&&"path"!==mm.field)continue;
      var hl=mm.value&&mm.value.highlight;if(!hl||!hl.ranges||!hl.ranges.length)continue;
      var ids=[];if(mm.value.text&&"function"==typeof mm.value.text.forEach)mm.value.text.forEach(function(tok,id){ids.push(id)});
      for(var q=0;q<hl.ranges.length;q++){var rg=hl.ranges[q],len=rg.end-rg.start,pick=null,amb=false;
        for(var k=0;k<ids.length;k++){var id=ids[k];
          var tv=terms[id]&&terms[id].value;if("string"!=typeof tv||tv.length!==len)continue;
          var tl=Pt(tv),best=null;
          for(var wi=0;wi<words.length;wi++){var w=words[wi],off=tl.indexOf(w);
            if(off<0||off+w.length>tl.length)continue;
            if(!best||w.length>best.len||(w.length===best.len&&off<best.off))best={off:off,len:w.length}}
          if(!best)continue;
          /* every term long enough to have produced this range must agree on the mark:
             if they disagree, the range is not attributable to one term, and the
             shipped mark is left exactly as the shipped worker wrote it */
          if(!pick)pick=best;
          else if(pick.off!==best.off||pick.len!==best.len){amb=true;break}}
        if(pick&&!amb){rg.start=rg.start+pick.off;rg.end=rg.start+pick.len;
          /* the bundle renders a mark as min(end,start+value): pin the length to the
             query word, and clear the "spelling correction" marker (-1) on a range
             that is a literal match of what was typed */
          rg.value=pick.len;__infixStats.narrowed++}
        else{__infixStats.narrowSkip++;if(amb)__infixStats.ambiguous++}}}}}catch(t){__tierRecord(t)}}})}
