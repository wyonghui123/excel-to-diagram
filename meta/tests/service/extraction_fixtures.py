# -*- coding: utf-8 -*-
"""文档抽取测试夹具：XML / OFD / PDF / 图片 / ZIP 电子凭证包。"""

import io
import zipfile

CN_XML = """<?xml version="1.0" encoding="UTF-8"?>
<EInvoice xmlns="http://www.chinatax.gov.cn/dataspec/">
  <Header><EIid>fee-invoice-0001</EIid></Header>
  <EInvoiceData>
    <SellerInformation>
      <SellerIdNum>91310000MA1K000001</SellerIdNum>
      <SellerName>示例科技有限公司</SellerName>
    </SellerInformation>
    <BuyerInformation>
      <BuyerIdNum>91310000MA1K000002</BuyerIdNum>
      <BuyerName>示例采购有限公司</BuyerName>
    </BuyerInformation>
    <BasicInformation>
      <TotalAmWithoutTax>100.00</TotalAmWithoutTax>
      <TotalTaxAm>13.00</TotalTaxAm>
      <TotalTax-includedAmount>113.00</TotalTax-includedAmount>
      <RequestTime>2026-11-01</RequestTime>
      <InvoiceNumber>24312000000012345678</InvoiceNumber>
      <InvoiceType>电子发票（增值税专用发票）</InvoiceType>
    </BasicInformation>
    <IssuItemInformation>
      <ItemName>技术服务费</ItemName>
      <Quantity>1</Quantity>
      <UnitPrice>100.00</UnitPrice>
      <TaxRate>0.06</TaxRate>
      <ItemAmount>100.00</ItemAmount>
      <TaxAmount>6.00</TaxAmount>
    </IssuItemInformation>
  </EInvoiceData>
</EInvoice>
"""

RED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<EInvoice>
  <SellerName>示例科技有限公司</SellerName>
  <SellerIdNum>91310000MA1K000001</SellerIdNum>
  <BuyerName>示例采购有限公司</BuyerName>
  <BuyerIdNum>91310000MA1K000002</BuyerIdNum>
  <InvoiceNumber>24312000000012345679</InvoiceNumber>
  <RequestTime>2026-11-02</RequestTime>
  <InvoiceType>电子发票（增值税专用发票）（红字）</InvoiceType>
  <TotalAmWithoutTax>-100.00</TotalAmWithoutTax>
  <TotalTaxAm>-13.00</TotalTaxAm>
  <TotalTax-includedAmount>-113.00</TotalTax-includedAmount>
</EInvoice>
"""

OVERSEAS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<EInvoice>
  <SellerName>Example GmbH</SellerName>
  <SellerIdNum>DE123456789</SellerIdNum>
  <InvoiceNumber>DE-2026-0001</InvoiceNumber>
  <RequestTime>2026-11-03</RequestTime>
  <Currency>EUR</Currency>
  <TotalTax-includedAmount>119.00</TotalTax-includedAmount>
</EInvoice>
"""

DOCTYPE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///c:/windows/win.ini">]>
<EInvoice><SellerName>&xxe;</SellerName></EInvoice>
"""


def xml_bytes(text: str = CN_XML) -> bytes:
    return text.encode('utf-8')


def zip_bytes(members, compression=zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=compression) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def ofd_bytes() -> bytes:
    page = """<?xml version="1.0" encoding="UTF-8"?>
<ofd:Page xmlns:ofd="http://www.ofdspec.org/2016">
  <ofd:Area><ofd:PhysicalBox>0 0 210 297</ofd:PhysicalBox></ofd:Area>
  <ofd:Content><ofd:Layer>
    <ofd:TextObject ID="1" Boundary="20 20 100 8">
      <ofd:TextCode X="20" Y="20">电子发票（增值税专用发票）</ofd:TextCode></ofd:TextObject>
    <ofd:TextObject ID="2" Boundary="20 30 100 8">
      <ofd:TextCode X="20" Y="30">发票号码：24312000000012345678</ofd:TextCode></ofd:TextObject>
    <ofd:TextObject ID="3" Boundary="20 40 100 8">
      <ofd:TextCode X="20" Y="40">开票日期：2026年11月01日</ofd:TextCode></ofd:TextObject>
    <ofd:TextObject ID="4" Boundary="20 50 100 8">
      <ofd:TextCode X="20" Y="50">销售方名称：示例科技有限公司</ofd:TextCode></ofd:TextObject>
    <ofd:TextObject ID="5" Boundary="20 60 120 8">
      <ofd:TextCode X="20" Y="60">销售方纳税人识别号：91310000MA1K000001</ofd:TextCode></ofd:TextObject>
    <ofd:TextObject ID="6" Boundary="20 70 100 8">
      <ofd:TextCode X="20" Y="70">购买方名称：示例采购有限公司</ofd:TextCode></ofd:TextObject>
    <ofd:TextObject ID="7" Boundary="20 80 120 8">
      <ofd:TextCode X="20" Y="80">购买方纳税人识别号：91310000MA1K000002</ofd:TextCode></ofd:TextObject>
    <ofd:TextObject ID="8" Boundary="20 90 100 8">
      <ofd:TextCode X="20" Y="90">价税合计（小写）：￥113.00</ofd:TextCode></ofd:TextObject>
  </ofd:Layer></ofd:Content>
</ofd:Page>
"""
    ofd_xml = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
               "<ofd:OFD xmlns:ofd=\"http://www.ofdspec.org/2016\"/>")
    return zip_bytes({
        'OFD.xml': ofd_xml,
        'Doc_0/Pages/Page_0/Content.xml': page,
    })


def package_bytes(xml: bytes = None) -> bytes:
    return zip_bytes({'invoice.xml': xml or xml_bytes()})


def make_pdf(lines) -> bytes:
    """用 Type0 + UniGB-UCS2-H 生成可被 pdfplumber 抽取中文的单页 PDF。"""
    content_parts = []
    y = 780
    for line in lines:
        hexstr = line.encode('utf-16-be').hex().upper()
        content_parts.append(
            "BT /F1 12 Tf 40 %d Td <%s> Tj ET" % (y, hexstr))
        y -= 22
    content = "\n".join(content_parts).encode('ascii')
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n"
        + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light "
        b"/Encoding /UniGB-UCS2-H /DescendantFonts [6 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += str(index).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += ("%010d 00000 n \n" % offset).encode()
    out += (b"trailer\n<< /Size " + str(len(objects) + 1).encode()
            + b" /Root 1 0 R >>\nstartxref\n" + str(xref).encode()
            + b"\n%%EOF\n")
    return bytes(out)


PDF_LINES = (
    '电子发票（增值税专用发票）',
    '发票号码：24312000000012345678',
    '开票日期：2026年11月01日',
    '销售方名称：示例科技有限公司',
    '销售方纳税人识别号：91310000MA1K000001',
    '购买方名称：示例采购有限公司',
    '购买方纳税人识别号：91310000MA1K000002',
    '合计金额：￥100.00',
    '合计税额：￥13.00',
    '价税合计（小写）：￥113.00',
)


def text_pdf_bytes() -> bytes:
    return make_pdf(PDF_LINES)


def scanned_pdf_bytes() -> bytes:
    return make_pdf([])


def jpg_bytes() -> bytes:
    return (b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01'
            b'\x00\x00\xff\xd9')