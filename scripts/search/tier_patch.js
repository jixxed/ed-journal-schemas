var __tierInput=null;
function __tierCapture(){return S({name:"tier-capture",onTextQuery(t){__tierInput="string"==typeof t.input?t.input:null}})}
function __tierWeight(t,r){for(var e=0;e<t.length;e++)if(t[e].name===r){var l=t[e].meta;return l&&null!=l.weight?l.weight:1}return 1}
function __tierOf(t,r,e){var l=t.value&&t.value.text;if(!l||"function"!=typeof l.forEach)return-1;var n=2;return l.forEach(function(t,l){r.has(l)?n=0:e.has(l)&&n>1&&(n=1)}),n}
function __tierApply(t,r,e){var l=t.query&&t.query.values,n=t.items;if(!l||!n)return;
var i=new Set,s=new Set,a=__tierInput;
for(var c=0;c<l.length;c++){var h=l[c],u=h.range;
if("string"!=typeof a||!u||"number"!=typeof u.start||"number"!=typeof u.end)continue;
var d=a.slice(u.start,u.end);if(!d.length)continue;
var f=r.index&&"function"==typeof r.index.get?r.index.get(Pt(d)):void 0;
if(null==f)continue;i.add(f);
if(h.value&&"function"==typeof h.value.forEach)h.value.forEach(function(t){s.add(t)})}
var o=i.size>0,g=e&&e.fields?e.fields:[];
for(var p=0;p<n.length;p++){var v=n[p].matches||[],m=0;
if(o){m=2;var b=-1,hp=false;
for(var y=0;y<v.length;y++){var w=__tierOf(v[y],i,s);if(w<0)continue;
if("title"===v[y].field||"path"===v[y].field)hp=true;
var _=__tierWeight(g,v[y].field);b<_?(b=_,m=w):_===b&&w<m&&(m=w)}
b<0&&(m=0);if(!hp)m=3}
n[p].__tier=m}
n.sort(function(t,r){return t.__tier-r.__tier});
for(var k=0;k<n.length;k++)delete n[k].__tier}
function __tierOrder(){return S({name:"tier-order",onTextResult(t,r,e){try{__tierApply(t,r,e)}catch(t){__tierRecord(t)}}})}
function __tierRecord(t){try{(self.__tierErrors||(self.__tierErrors=[])).push(String(t&&t.message||t))}catch(t){}}
