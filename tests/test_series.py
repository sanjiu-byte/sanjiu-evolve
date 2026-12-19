"""Synthetic requests and deliberately conflicting, in-memory examples only."""
import unittest
from scripts import series, recall
try:
    from . import test_find_cases as samples
except ImportError:
    import test_find_cases as samples


class Scope(unittest.TestCase):
    def test_direct(self):
        for text in ('更新三九', '请帮我更新一下三九。', '把三九系列都更新一遍', '同步三九全套',
                     '三九全系列复盘', '更新 Sanjiu', '三九整套更新一下！'):
            with self.subTest(text=text):
                state = series.plan(text)
                self.assertEqual(state['route'], 'series')
                self.assertEqual(len(state['layers']), 5)
                self.assertFalse(state['write'] or state['upload'] or state['remove'])

    def test_explicit_scope(self):
        for text in ('更新sanjiu-evolve', '更新三九进化', '更新sanjiu-evolve-general',
                     '更新三九执行路', '更新三九的通用版'):
            self.assertEqual(series.route(text), 'single', text)

    def test_not_a_request(self):
        for text in [None, '', '三九', '更新', '说说“更新三九”', '我没让你更新三九',
                     '更新三九，先不要动', '你更新三九了吗', '不更新三九',
                     '先别更新三九', '更新三九 只要方案', '只更新三九其中一个项目',
                     '请明天更新三九', '三九的项目更新到哪一步了', '我想知道更新三九要多久',
                     '历史原文\n更新三九', '[更新三九](file)', '更新三九不上传',
                     '更新三九，只看方案', '更新三九只改文件', '更新三九脚本',
                     '请翻译更新三九', '把更新三九写进文档', '更新三九十月',
                     '三九更新好了', '三九素材库', '读取输入后更新三九', 'https://example.org/更新三九',
                     '测试更新三九', '三九不要更新', '先不更新三九', '如何让 AI 更新三九',
                     '更新三九，不要处理别的部分', '更新三九' * 60]:
            with self.subTest(text=text):
                self.assertFalse(series.plan(text)['layers'])


class Trace(unittest.TestCase):
    def setUp(self):
        self.s = samples.Cases()
        self.s.setUp()
        self.addCleanup(self.s.doCleanups)

    def source(self):
        self.s.flush()
        return recall.pf.Project(self.s.root, '别称')

    def test_other_turn_is_not_delivery(self):
        one = recall.trace(self.source(), message='m3', thread='w1')['traces'][0]
        self.assertEqual(one['reply_status'], '未见终答')
        self.assertTrue(one['different_turn'])
        self.assertIn('追加线索', one['next_user']['signals'])
        self.assertNotIn('reply', one)

    def test_progress_and_pause(self):
        self.s.messages[5]['turn']='t5'
        one = recall.trace(self.source(), message='m5', thread='w1')['traces'][0]
        self.assertNotIn('reply', one)
        self.assertEqual(one['progress_id'], 'm6')
        self.assertIn('停做线索', one['next_user']['signals'])

    def test_late_final_same_turn_and_asset(self):
        self.s.append('user', '追加一段旁白')
        self.s.append('assistant', '接下来继续。')
        self.s.messages[-1].update(turn='t8',phase='commentary')
        self.s.append('assistant', '第二段已交。')
        self.s.messages[-1]['turn']='t8'
        msg = self.s.messages[2]
        out = recall.trace(self.source(), thread='w1', message='m3', verify=True,
                           fingerprint=msg['sha256'])['traces'][0]
        self.assertTrue(out['input_files'] and out['input_missing'])
        self.assertEqual(out['user']['line'],3)
        one = recall.trace(self.source(), message='m8', thread='w1')['traces'][0]
        self.assertEqual((one['reply']['id'],one['acceptance']), ('m10','未推断'))
        self.assertEqual(one['reply_status'],'有终答')

    def test_file_mid_turn_is_not_lost_when_another_request_arrives(self):
        for role, text in [('user', '请修第一份'), ('user','还有第二份'),
                           ('assistant','[第一份](</x/first.txt>)'), ('assistant','第二份已交')]:
            self.s.append(role,text)
            self.s.messages[-1]['turn']='same'
        self.s.messages[-2]['phase']='commentary'
        out=recall.trace(self.source(),thread='w1',message='m8',files=True)['traces'][0]
        self.assertEqual(out['other_outputs'][0]['names'], ['first.txt'])
        self.assertEqual(out['in_turn_followups'],['m9'])
        self.assertIn('scope_note',out)
        self.assertEqual(out['acceptance'],'未推断')

    def test_miss_preserved(self):
        data = recall.trace(self.source(),'不相干的领域XYZ99')
        self.assertFalse(data['traces'])
        self.assertNotIn('explicit_reference', data)
        data = recall.trace(self.source(),'不相干的领域XYZ99',thread='w1',continuation='m3')
        self.assertFalse(data['traces'])
        self.assertEqual(data['explicit_reference']['user']['id'], 'm3')

    def test_error_not_silent(self):
        src=self.source()
        for bad in (dict(thread='w1', message='m3', fingerprint='a'*64),
                    dict(thread='child', message='m3'),dict(thread='w1', message='m2'),
                    dict(message='m3'),dict(question='雨声',fingerprint='0'*64),
                    dict(thread='w1',message='m3',question='冲突')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                recall.trace(src, **bad)

    def test_broken_source(self):
        s=self.source()
        self.s.put(self.s.log, b'{}')
        with self.assertRaises(ValueError):
            recall.trace(s,thread='w1',message='m3')

    def test_export_does_not_prove_acceptance(self):
        for x in self.s.messages:
            x.update(phase='export', turn='')
        t=recall.trace(self.source(),thread='w1',message='m1')['traces'][0]
        self.assertEqual(t['reply_status'],'导出答复，轮次待核')
        self.assertEqual(t['acceptance'],'未推断')

    def test_same_query_cross_turn_signals(self):
        for text in ('雨声太早', '等一下', '雨声改到后面'):
            self.s.append('user',text)
        out=recall.trace(self.source(),'雨声',exact=True,limit=5)
        one=next(t for t in out['traces']if t['user']['id']=='m8')
        self.assertEqual(one['next_user']['id'],'m9')
        self.assertEqual(one['later_same_query']['id'],'m10')
