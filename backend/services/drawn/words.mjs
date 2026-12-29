// The words a screen shows, read from its code: every text between tags, every
// quoted string a tag shows (`{"Open"}`, `{done ? "Done" : "Open"}`) and the
// words of the attributes a person reads or hears (placeholder, title, alt,
// aria-label). Nothing a comparison, a class or a call takes.
//
// stdin: [{"id": string, "code": string, "kind"?: "ts"}]   stdout: {"<id>": [string]}
// (with --said: {"<id>": {"words": [string], "said": [{language: text}]}})
import ts from "typescript";

const SPOKEN = new Set(["placeholder", "title", "alt", "aria-label", "label"]);

// THE CODES JSX DECODES. `<p>Don&apos;t</p>` shows "Don't": JSX decodes the
// XHTML named codes and `&#…;` numbers in the text between tags and in a quoted
// attribute, and nothing else — a "…" string inside `{}` is shown as written.
// Read raw, the word was listed with its code and its translation never matched
// what the page shows (review of #98). The same 253 names as TypeScript, SWC and
// Babel decode (`decodeEntities`); tested against Python's HTML 4 list + apos.
const ENTITIES = new Map("AElig:198,Aacute:193,Acirc:194,Agrave:192,Alpha:913,Aring:197,Atilde:195,Auml:196,Beta:914,Ccedil:199,Chi:935,Dagger:8225,Delta:916,ETH:208,Eacute:201,Ecirc:202,Egrave:200,Epsilon:917,Eta:919,Euml:203,Gamma:915,Iacute:205,Icirc:206,Igrave:204,Iota:921,Iuml:207,Kappa:922,Lambda:923,Mu:924,Ntilde:209,Nu:925,OElig:338,Oacute:211,Ocirc:212,Ograve:210,Omega:937,Omicron:927,Oslash:216,Otilde:213,Ouml:214,Phi:934,Pi:928,Prime:8243,Psi:936,Rho:929,Scaron:352,Sigma:931,THORN:222,Tau:932,Theta:920,Uacute:218,Ucirc:219,Ugrave:217,Upsilon:933,Uuml:220,Xi:926,Yacute:221,Yuml:376,Zeta:918,aacute:225,acirc:226,acute:180,aelig:230,agrave:224,alefsym:8501,alpha:945,amp:38,and:8743,ang:8736,apos:39,aring:229,asymp:8776,atilde:227,auml:228,bdquo:8222,beta:946,brvbar:166,bull:8226,cap:8745,ccedil:231,cedil:184,cent:162,chi:967,circ:710,clubs:9827,cong:8773,copy:169,crarr:8629,cup:8746,curren:164,dArr:8659,dagger:8224,darr:8595,deg:176,delta:948,diams:9830,divide:247,eacute:233,ecirc:234,egrave:232,empty:8709,emsp:8195,ensp:8194,epsilon:949,equiv:8801,eta:951,eth:240,euml:235,euro:8364,exist:8707,fnof:402,forall:8704,frac12:189,frac14:188,frac34:190,frasl:8260,gamma:947,ge:8805,gt:62,hArr:8660,harr:8596,hearts:9829,hellip:8230,iacute:237,icirc:238,iexcl:161,igrave:236,image:8465,infin:8734,int:8747,iota:953,iquest:191,isin:8712,iuml:239,kappa:954,lArr:8656,lambda:955,lang:9001,laquo:171,larr:8592,lceil:8968,ldquo:8220,le:8804,lfloor:8970,lowast:8727,loz:9674,lrm:8206,lsaquo:8249,lsquo:8216,lt:60,macr:175,mdash:8212,micro:181,middot:183,minus:8722,mu:956,nabla:8711,nbsp:160,ndash:8211,ne:8800,ni:8715,not:172,notin:8713,nsub:8836,ntilde:241,nu:957,oacute:243,ocirc:244,oelig:339,ograve:242,oline:8254,omega:969,omicron:959,oplus:8853,or:8744,ordf:170,ordm:186,oslash:248,otilde:245,otimes:8855,ouml:246,para:182,part:8706,permil:8240,perp:8869,phi:966,pi:960,piv:982,plusmn:177,pound:163,prime:8242,prod:8719,prop:8733,psi:968,quot:34,rArr:8658,radic:8730,rang:9002,raquo:187,rarr:8594,rceil:8969,rdquo:8221,real:8476,reg:174,rfloor:8971,rho:961,rlm:8207,rsaquo:8250,rsquo:8217,sbquo:8218,scaron:353,sdot:8901,sect:167,shy:173,sigma:963,sigmaf:962,sim:8764,spades:9824,sub:8834,sube:8838,sum:8721,sup:8835,sup1:185,sup2:178,sup3:179,supe:8839,szlig:223,tau:964,there4:8756,theta:952,thetasym:977,thinsp:8201,thorn:254,tilde:732,times:215,trade:8482,uArr:8657,uacute:250,uarr:8593,ucirc:251,ugrave:249,uml:168,upsih:978,upsilon:965,uuml:252,weierp:8472,xi:958,yacute:253,yen:165,yuml:255,zeta:950,zwj:8205,zwnj:8204".split(",").map((p) => { const [k, v] = p.split(":"); return [k, Number(v)]; }));

export function decoded(s) {
  return String(s).replace(/&((#((\d+)|x([\da-fA-F]+)))|(\w+));/g, (m, _a, _n, _d, dec, hex, word) => {
    const code = dec ? parseInt(dec, 10) : hex ? parseInt(hex, 16) : ENTITIES.get(word);
    if (code === undefined || !(code >= 0 && code <= 0x10ffff)) return m;
    return String.fromCodePoint(code);
  });
}

export function norm(s) {
  return String(s).replace(/\s+/g, " ").trim();
}

function worded(s) {
  return /\p{L}/u.test(s);
}

// A string literal is shown when the value of the expression it sits in is
// what the tag renders: itself, a branch of a choice, a fallback.
function shown(node) {
  let at = node;
  for (;;) {
    const up = at.parent;
    if (!up) return false;
    if (ts.isJsxExpression(up)) return !ts.isJsxAttribute(up.parent) || SPOKEN.has(up.parent.name.getText());
    if (ts.isParenthesizedExpression(up)) { at = up; continue; }
    if (ts.isConditionalExpression(up) && up.condition !== at) { at = up; continue; }
    if (ts.isBinaryExpression(up) && up.right === at && [ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken,
      ts.SyntaxKind.AmpersandAmpersandToken].includes(up.operatorToken.kind)) { at = up; continue; }
    return false;
  }
}

// A sentence with a place for a value, `<Sentence text="If {email} has …" email={…} />`,
// is listed whole, places and all; a text kept to be shown later is marked where it
// is written, `toShow("…")` (`@/sdk/words`), in a page, a server page or a route.
function sentenceText(node) {
  if (!ts.isJsxAttribute(node) || node.name.getText() !== "text" || !node.initializer) return null;
  const tag = node.parent?.parent;
  if (!tag || !(ts.isJsxOpeningElement(tag) || ts.isJsxSelfClosingElement(tag)) || tag.tagName.getText() !== "Sentence") return null;
  const init = node.initializer;
  if (ts.isStringLiteral(init)) return decoded(init.text);
  const inner = ts.isJsxExpression(init) ? init.expression : null;
  return inner && (ts.isStringLiteral(inner) || ts.isNoSubstitutionTemplateLiteral(inner)) ? inner.text : null;
}

function markedText(node) {
  if (!ts.isCallExpression(node) || !ts.isIdentifier(node.expression) || node.expression.text !== "toShow") return null;
  const [arg] = node.arguments;
  return node.arguments.length === 1 && (ts.isStringLiteral(arg) || ts.isNoSubstitutionTemplateLiteral(arg)) ? arg.text : null;
}

export function wordsOf(code, kind = "tsx") {
  const file = ts.createSourceFile(`x.${kind}`, code, ts.ScriptTarget.Latest, true,
    kind === "ts" ? ts.ScriptKind.TS : ts.ScriptKind.TSX);
  const out = new Set();
  const add = (s) => { const n = norm(s); if (n && worded(n)) out.add(n); };
  const visit = (node) => {
    const whole = sentenceText(node) ?? markedText(node);
    if (whole !== null) add(whole);
    if (ts.isJsxText(node)) add(decoded(node.text));
    else if (ts.isJsxAttribute(node) && SPOKEN.has(node.name.getText()) && node.initializer && ts.isStringLiteral(node.initializer)) add(decoded(node.initializer.text));
    else if ((ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && shown(node)) add(node.text);
    ts.forEachChild(node, visit);
  };
  visit(file);
  return [...out];
}

// What a page says in every language itself: `t({ en: "Save", ar: "حفظ" })`
// — each call whose one argument is an object of plain strings, as
// `{language: text}`. The page's own translations, beside the words table.
export function saidOf(code) {
  const file = ts.createSourceFile("x.tsx", code, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const out = [];
  const visit = (node) => {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === "t"
        && node.arguments.length === 1 && ts.isObjectLiteralExpression(node.arguments[0])) {
      const said = {};
      let plain = true;
      for (const p of node.arguments[0].properties) {
        if (!ts.isPropertyAssignment(p)) { plain = false; break; }
        const key = ts.isIdentifier(p.name) || ts.isStringLiteral(p.name) ? p.name.text : null;
        const v = p.initializer;
        if (key === null || !(ts.isStringLiteral(v) || ts.isNoSubstitutionTemplateLiteral(v))) { plain = false; break; }
        said[key] = norm(v.text);
      }
      if (plain && Object.keys(said).length) out.push(said);
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return out;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  let input = "";
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", (c) => { input += c; });
  process.stdin.on("end", () => {
    const out = {};
    // `--said`: each code's words and its own translations, `{words, said}`.
    const both = process.argv.includes("--said");
    for (const { id, code, kind } of JSON.parse(input || "[]")) {
      const text = String(code || "");
      const k = kind === "ts" ? "ts" : "tsx";
      out[id] = both ? { words: wordsOf(text, k), said: k === "ts" ? [] : saidOf(text) } : wordsOf(text, k);
    }
    process.stdout.write(JSON.stringify(out));
  });
}
