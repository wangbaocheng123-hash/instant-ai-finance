"""Synthetic Chinese inquiries only. Never load a client database."""
import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from intent import classify, inquiry_topic, question_key, technical_question, WOOD_KIND


class TopicTests(unittest.TestCase):
    def topic(self,body):
        tags=','.join(map(str,classify(body)[0]))
        return inquiry_topic(body,tags)

    def test_wood_identification(self):
        for text in ['这是什么木头？','请问师傅，那是什么木材','这块料是啥木？','哪种树种',
                     '斧柄用的是什么木头？','这块木头叫什么名字','斧柄是松木吗？','这个是红花梨吗']:
            with self.subTest(text=text):
                self.assertEqual(self.topic(text),'wood')
                self.assertFalse(technical_question(text))

    def test_wood_topic_does_not_unlock_knowledge(self):
        text='柄头里面的木头是什么树种？'
        self.assertEqual(self.topic(text),'wood')
        self.assertNotEqual(question_key(text),WOOD_KIND)

    def test_structural_questions_and_transcriptions(self):
        for text in ['把柄头掏空再加榫，柄头不就断了吗？','往新斧柄上打楔子不会裂吗',
                     '锛头里面开个卯，不就断了么[疑问]','奔头里打个契子，不会裂吗？',
                     '里面加个隼，不就断了吗','这斧把里打一个锲子会不会开裂',
                     '榫卯是怎么锁住的？','刃口角度多少度？','木头怎么防裂？',
                     '如何固定锤头','老师，榫头开多深','这个楔子是啥原理？']:
            with self.subTest(text=text):
                self.assertTrue(technical_question(text))
                self.assertEqual(self.topic(text),'tech')

    def test_adze_mechanisms_and_spoken_variants(self):
        for text in ['凿子加楔有什么作用？','柄头加榫钉会不会断？',
                     '把暗隼嵌在侧面会不会劈开', '这个錛頭是怎样取下来的？',
                     '装锛之前要不要打孔？','两根木条上的机关怎么锁住？',
                     '铁和木头该怎样连接才牢固？','这样装奔头的角度对不对？',
                     '铁锛头是怎么连接到木柄上的？','这下还不就断了吗？',
                     '安装时角度是多少？','锛头上的小机关是干什么用的，怎么固定？']:
            with self.subTest(text=text):
                self.assertTrue(technical_question(text))
                self.assertEqual(self.topic(text),'tech')

    def test_exclamations_and_assertions_do_not_create_inquiries(self):
        for text in ['柄头里面加个榫，那柄头就断了！','斧柄里打个楔子不会裂。',
                     '这么做肯定开裂','这个榫卯结构真好看！','老爷子手艺真好',
                     '原来如此，我终于知道怎么固定斧柄了','这榫卯怎么这么巧！',
                     '我家木柄这么多年都没坏','榫头太薄，受力容易断。','楔子越打越紧。','']:
            with self.subTest(text=text):
                self.assertFalse(technical_question(text))

    def test_retorts_and_explanations_are_not_questions(self):
        for text in ['你见过这样的锛头吗，用过吗，我见过类似的木工工具。',
                     '榫卯做法怎么会像你这么做', '装锛头用不多长时间，学会了就容易',
                     '问题是这个楔子怎么打进去也没起到什么作用，斧子一用力就松了。']:
            with self.subTest(text=text):
                self.assertFalse(technical_question(text))

    def test_trade_and_product_requests(self):
        examples={'这个榫卯凳多少钱？':'buy','有没有购买链接？':'buy','能帮我做一个榫卯凳吗？':'custom',
                  '能定制吗，多少钱？':'custom','我收到的斧柄开裂了，怎么退货？':'service',
                  '快递什么时候到？':'service','这个产品尺寸是多少？':'product','几岁孩子适合用？':'product',
                  '可以洽谈合作吗？':'other','可以来拜师吗？':'other'}
        for text,topic in examples.items():
            with self.subTest(text=text):
                self.assertEqual(self.topic(text),topic)
                self.assertFalse(technical_question(text))

    def test_technical_hypothesis_precedes_keyword_only_after_sales(self):
        self.assertEqual(inquiry_topic('楔子打进去会开裂吗？','2,3'),'tech')
        self.assertEqual(inquiry_topic('我买的榫头已经开裂了','2'),'service')

    def test_operator_corrections_win_over_keywords(self):
        text='这是什么木头？'
        self.assertEqual(inquiry_topic(text,'3,6'),'wood')
        for tags,topic in [('0','buy'),('1','custom'),('2','service'),('3','product'),
                           ('4','other'),('5','other'),('6','other'),('7','other'),('8','other')]:
            self.assertEqual(inquiry_topic(text,tags,modified=True),topic)
        self.assertEqual(inquiry_topic(text,'8'),'other')
        self.assertEqual(inquiry_topic('怎么开槽？','7'),'other')


if __name__=='__main__':unittest.main(verbosity=2)
