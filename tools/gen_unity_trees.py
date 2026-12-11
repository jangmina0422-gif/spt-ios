# Builds tools/local/unity_trees.json (dm/gfx/tools/unity_trees.json in the engine): the release type trees of Unity's Shader (class 48) and ComputeShader (class 72)
# for every Unity version from 3.4 to 6000.7, so shader_split.py can read a game's stripped serialized files (no type trees, no bundle to borrow one from) by the
# Unity version written in the file (unityfs.version_tree).
# Source: UnityPy's type tree package (UnityPy/resources/lzma.tpk, MIT, github.com/K0lb3/UnityPy; data from AssetRipper's TypeTreeDumps), read with tpk_ar (MIT).
# Usage: python tools/gen_unity_trees.py <path to tpk_ar's source folder> <lzma.tpk> <out.json>
# The MIT notice of UnityPy goes with the table as tools/local/unity_trees.LICENSE (dm/gfx/tools/unity_trees.LICENSE in the engine).
import io, json, sys
sys.path.insert(0, sys.argv[1])
from tpk_ar import TpkFile

CLASSES = (48, 72)
blob = TpkFile.parse(io.BytesIO(open(sys.argv[2], 'rb').read())).GetDataBlob()
S, N = blob.StringBuffer, blob.NodeBuffer
ids, nodes, strings, sidx = {}, [], [], {}

def s(i):
    t = S[i]
    if t not in sidx: sidx[t] = len(strings); strings.append(t)
    return sidx[t]

def node(i):   # TPK node id → index in nodes (shared subtrees stay shared)
    if i in ids: return ids[i]
    n = N[i]
    kids = [node(k) for k in n.SubNodes]
    ids[i] = len(nodes); nodes.append([s(n.TypeName), s(n.Name), n.MetaFlag, kids])
    return ids[i]

classes = {}
for cid in CLASSES:
    rows = []
    for v, c in blob.ClassInformation[cid]:
        root = node(c.ReleaseRootNode) if c is not None and c.ReleaseRootNode is not None else None
        rows.append([list(v.as_tuple()), root])
    classes[str(cid)] = rows
out = {'about': 'Unity release type trees of Shader (48) and ComputeShader (72) by Unity version, written by tools/gen_unity_trees.py from UnityPy\'s lzma.tpk '
                '(UnityPy: MIT License, Copyright (c) 2019-2026 K0lb3; the notice is in unity_trees.LICENSE)',
       'version_types': 'a b c f p x', 'strings': strings, 'nodes': nodes, 'classes': classes}
with open(sys.argv[3], 'w') as f: json.dump(out, f, separators=(',', ':'))
print(f'{len(nodes)} nodes, {len(strings)} strings, ' + ', '.join(f'class {k}: {len(v)} versions' for k, v in classes.items()))
