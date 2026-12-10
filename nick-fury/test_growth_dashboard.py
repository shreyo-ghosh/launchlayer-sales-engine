"""Test the actual inline dashboard model without network or private data."""
import shutil
import subprocess
import unittest
from pathlib import Path

class GrowthDashboardTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js unavailable")
    def test_growth_model(self):
        html=(Path(__file__).resolve().parents[1]/"docs/friday-next/index.html").read_text()
        model=html.split("// BEGIN R10.2 GROWTH MODEL (pure, tested with synthetic fixtures)")[1].split("// END R10.2 GROWTH MODEL")[0]
        test=r"""
const assert=require('node:assert/strict');
const make=(id,age,views)=>({post_id:id,channel:'YouTube',format:'VIDEO_UNCLASSIFIED',published_at:'2026-01-01T00:00:00Z',observed_at:new Date(Date.parse('2026-01-01T00:00:00Z')+age*3600000).toISOString(),age_hours:age,checkpoint_hours:24,views,source:'native_social_metrics_v1'});
const a=make('a',25,0),b=make('a',27,130),c=make('b',26,100),bad=make('c',27,900);bad.age_hours=24;
const checkpoint=(...items)=>({channels:{YouTube:{state:'OBSERVED',posts:items.map(g=>({id:g.post_id,title:'Test '+g.post_id,published:g.published_at,format:g.format})),growth_observations:items}}});
const plan={previous_day_social:{channels:{YouTube:{trajectory:[{posts:[{id:'a',growth:a}]}]}}},social_analytics:{checkpoints:[checkpoint(a),checkpoint(b,c,bad)]}};
const rows=growthRows(plan);assert.equal(rows.length,2);
const row=rows.find(r=>r.id==='a');assert.equal(row.latest.views,130);assert.equal(row.points[24].views,0);
assert.equal(growthCount(null),'Unknown');assert.equal(growthCount(0),'0');
assert.match(growthRecommendation(row),/Confirm Short/);
assert.equal(growthRows({}).length,0);
assert.equal(growthRows({social_analytics:{checkpoints:[{channels:{YouTube:{state:'BLOCKED',posts:[{id:'a'}],growth_observations:[a]}}}]}}).length,0);
"""
        subprocess.run(["node","-e",model+test],check=True)
