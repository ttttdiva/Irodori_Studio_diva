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
