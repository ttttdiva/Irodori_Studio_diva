import {test} from "node:test";
import assert from "node:assert/strict";
import {voiceDisplayName, voiceOptionLabel} from "../src/features/generation/voice-display.js";
test("work and character labels are distinct without changing voice IDs",()=>{
 const v={id:"1",name:"まのさば｜遠野ハンナ"};
 assert.deepEqual(voiceDisplayName(v),{name:"遠野ハンナ",work:"まのさば",full:v.name});
 assert.equal(voiceOptionLabel(v,[v]),"遠野ハンナ");
 assert.equal(voiceOptionLabel(v,[v,{id:"2",name:"作品B｜遠野ハンナ"}]),v.name);
 assert.deepEqual(voiceDisplayName({name:"東北きりたん"}),{name:"東北きりたん",work:"",full:"東北きりたん"});
});
