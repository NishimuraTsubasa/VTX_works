"""ローカルで作る小さなPDFのみを使い、原文保存、段組み、確認フラグを検査。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import read_pdf_text as rt


def pdf(lines):
    stream=('BT /F1 10 Tf\n'+''.join(f'1 0 0 1 {x} {y} Tm ({t}) Tj\n' for x,y,t in lines)+'ET').encode('ascii')
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',
             b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
             b'<< /Type /Page /Parent 2 0 R /Contents 4 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> >>',
             b'<< /Length %d >>\nstream\n'%len(stream)+stream+b'\nendstream',
             b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    buf=bytearray(b'%PDF-1.5\n')
    positions=[]
    for n,raw in enumerate(objects,1):
        positions.append(len(buf))
        buf+=b'%d 0 obj\n'%n+raw+b'\nendobj\n'
    start=len(buf)
    buf+=b'xref\n0 6\n0000000000 65535 f \n'
    for pos in positions:
        buf+=b'%010d 00000 n \n'%pos
    buf+=b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n'%start
    return bytes(buf)


class TextPDF(unittest.TestCase):
    def test_original_and_page(self):
        page=rt.extract(pdf([(50,740,'Management expects improvements in steel margins.'),
                             (50,715,'Q1. Is production capacity sufficient?'),
                             (50,690,'A1. We expect sufficient capacity in the second half.')]),{})[0]
        self.assertEqual(page['page'],1)
        self.assertFalse(page['needs_review'])
        self.assertEqual(page['method'],'pdfium')
        self.assertIn('Q1. Is production capacity sufficient?',page['text'])
        self.assertTrue(page['text'].endswith('in the second half.'))

    def test_columns(self):
        lines=[(25,770,'This is a long heading covering the full width of the two columns in the business review.')]
        for n in range(8):
            lines.extend([(25,680-20*n,f'This is the left side of the business review {n}.'),
                          (325,680-20*n,f'This is the right side of the business review {n}.')])
        page=rt.extract(pdf(lines),{})[0]
        self.assertEqual(page['method'],'pdfium_columns')
        self.assertTrue(page['text'].startswith('This is a long heading'))
        self.assertLess(page['text'].index('review 7.'),page['text'].index('right side'))
        for _,_,line in lines:
            self.assertEqual(page['text'].count(line),1)

    def test_number_columns(self):
        lines=[]
        for n in range(8):
            lines.extend([(25,680-20*n,'Calculation of market and currency effects'),
                          (325,680-20*n,'1234 1234 1234 1234 1234 1234 1234')])
        self.assertEqual(rt.extract(pdf(lines),{})[0]['method'],'pdfium')

    def test_empty_or_sparse(self):
        with patch('read_pdf_text._ocr') as ocr:
            page=rt.extract(pdf([]),{})[0]
            ocr.assert_not_called()
        self.assertTrue(page['needs_review'])
        self.assertEqual((page['text'],page['method']),('','image_only'))
        self.assertTrue(rt.extract(pdf([(20,100,'Section 1')]),{})[0]['needs_review'])

    def test_ocr_review(self):
        with patch('read_pdf_text._ocr',return_value='Raw OCR may contain errors in financial disclosures.'):
            page=rt.extract(pdf([]),{'ocr':True})[0]
            self.assertEqual(page['method'],'ocr')
            self.assertTrue(page['needs_review'])
        with patch('read_pdf_text.shutil.which',return_value=None):
            page=rt.extract(pdf([]),{'ocr':True})[0]
            self.assertTrue(page['needs_review'])
            self.assertEqual(page['method'],'image_only')

    def test_resources(self):
        self.assertLessEqual(rt._scale(100000,100000)*100000,4800)
        with self.assertRaises(ValueError):rt._scale(0,800)
        with self.assertRaises(ValueError):rt.extract(pdf([]),{'text_max_pages':0})
        with self.assertRaises(ValueError):rt.extract(pdf([]),{'max_pdf_mb':0})
        with self.assertRaises(ValueError):rt.extract(b'Not a PDF',{})
        with self.assertRaises(ValueError):rt.extract(b'%PDF-1.7\nmalformed\n%%EOF',{})

    def test_unicode_and_controls(self):
        self.assertEqual(rt._clean('第一ライフ\r\nＱ 䬛\n社名\ufeff'),'第一ライフ\nＱ 䬛\n社名')
        self.assertEqual(rt._quality('市場の成長を考慮し、設備投資の拡大を計画しています。'),2)
        self.assertEqual(rt._quality('請求書(cid:123)(cid:45)'),0)


if __name__=='__main__':unittest.main()
