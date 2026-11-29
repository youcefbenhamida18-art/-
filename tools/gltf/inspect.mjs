import { NodeIO } from '@gltf-transform/core';
import { ALL_EXTENSIONS } from '@gltf-transform/extensions';
const io = new NodeIO().registerExtensions(ALL_EXTENSIONS);
const file = process.argv[2];
const doc = await io.read(file);
const root = doc.getRoot();
const anims = root.listAnimations();
const skins = root.listSkins();
const meshes = root.listMeshes();
console.log("FILE", file);
console.log(" scenes", root.listScenes().length, "nodes", root.listNodes().length, "meshes", meshes.length, "skins", skins.length, "anims", anims.length);
for (const s of skins) console.log("  SKIN", s.getName(), "joints", s.listJoints().length);
for (const a of anims) {
  const t = Math.max(...a.listChannels().map(c => {
    const s = c.getSampler(); const inp = s.getInput();
    return inp ? inp.getMax([])[0] : 0;
  }));
  console.log(`  ANIM "${a.getName()}" channels=${a.listChannels().length} dur=${t.toFixed(2)}s`);
}
let tris = 0, verts = 0;
for (const m of meshes) for (const p of m.listPrimitives()) {
  const pos = p.getAttribute('POSITION'); if (pos) verts += pos.getCount();
  const idx = p.getIndices(); if (idx) tris += idx.getCount()/3;
}
console.log(`  GEOM verts=${verts} tris=${Math.round(tris)}`);
const mats = root.listMaterials();
console.log("  MATS", mats.length, mats.slice(0,6).map(m=>m.getName()).join(","));
