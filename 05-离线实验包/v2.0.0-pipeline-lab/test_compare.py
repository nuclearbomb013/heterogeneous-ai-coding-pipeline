import unittest
from compare import compare
from csv import DictReader
from pathlib import Path
def rows():
    return list(DictReader(Path(__file__).with_name('synthetic.csv').read_text().splitlines()))
class Comparison(unittest.TestCase):
    def test_pairing(self):
        d=compare(rows(),'base','new',n=100)
        self.assertEqual(d['tasks'],2)
        self.assertEqual(d['second_minus_first'],0)
        self.assertEqual(d['paired_bootstrap_95'],[-.5,.5])
    def test_incomplete(self):
        with self.assertRaises(ValueError): compare(rows()[:-1],'base','new')
    def test_duplicates(self):
        with self.assertRaises(ValueError): compare(rows()+rows(),'base','new')
    def test_contradiction(self):
        data=rows()
        data[1]['severe_miss']='1'
        with self.assertRaises(ValueError): compare(data,'base','new')
