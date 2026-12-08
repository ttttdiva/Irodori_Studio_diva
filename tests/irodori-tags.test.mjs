import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {findContext,suggestions,acceptTag,searchTags,wrapTag,buildIrodoriTagGuide} from "../src/irodori-tags/core.js";
const rows=JSON.parse(readFileSync(new URL("../studio_backend/irodori_tags.json",import.meta.url),"utf8"));
test("official frequencies, Japanese lookup and English completion",()=>{
 assert.equal(rows.length,17425);
 assert.ok(searchTags(rows,"穏やか",{limit:10}).items.some(([tag])=>tag.includes("calm")));
 const c=findContext("[gent",5);
 assert.equal(c.kind,"free");
 assert.equal(suggestions(rows,c)[0].tag,"gentle");
 assert.equal(acceptTag("[gent",5,c,"gentle").text,"[gentle]");
 assert.equal(acceptTag("[gent, calm]こんにちは",5,c,"gentle").text,"[gentle, calm]こんにちは");
 assert.equal(acceptTag("<whi",4,findContext("<whi",4),"whisper").text,"<whisper></whisper>");
 assert.equal(wrapTag("こんにちは",0,5,"soft").text,"<soft>こんにちは</soft>");
 assert.match(buildIrodoriTagGuide(rows,"優しく"),/gentle/);
});
test("Japanese translations cover the official dictionary and are searchable",()=>{
 const translations=JSON.parse(readFileSync(new URL("../studio_backend/irodori_tags_ja.json",import.meta.url),"utf8"));
 assert.equal(Object.keys(translations).length,rows.length);
 assert.equal(new Set(rows.map(([tag])=>tag)).size,rows.length);
 for(const [tag] of rows) assert.ok(typeof translations[tag]==="string" && translations[tag].trim(),tag);
 const translated=rows.map(([tag,tier])=>[tag,tier,translations[tag]]);
 const match=translated.find(([tag,,ja])=>tag==="gentle"&&ja.includes("優"));
 assert.ok(match);
 assert.ok(searchTags(translated,"優しい",{limit:100}).items.some(([tag])=>tag==="gentle"));
 assert.ok(suggestions(translated,findContext("[優しい",4)).some(item=>item.tag==="gentle"));
});
