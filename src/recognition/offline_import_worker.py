"""Fixed offline extraction child. No DB, account authority or network access."""
import json,os,sys
from pathlib import Path

def refine_blocks(image, rows, recognize):
    """Re-read a larger local crop without correcting any source characters."""
    import re
    def normalized(text):
        return re.sub(r'\s+', '', text).replace('（', '(').replace('）', ')')
    checked=0
    for row in rows:
        if not .5 <= row['confidence'] < .95:continue
        checked+=1
        if checked>48:break
        x1,y1,x2,y2=row['bbox'];height=max(12,y2-y1)
        for horizontal,vertical in ((.4,.35),(.08,.08),(0,0)):
            bounds=(max(0,int(x1-height*horizontal)),max(0,int(y1-height*vertical)),
                    min(image.width,int(x2+height*horizontal+1)),min(image.height,int(y2+height*vertical+1)))
            crop=image.crop(bounds)
            if crop.width<=0 or crop.height<=0 or crop.width*crop.height*4>4_000_000:continue
            from PIL import Image,ImageOps
            crop=crop.resize((crop.width*2,crop.height*2),Image.Resampling.LANCZOS)
            for method,rendered in (('COLOR',crop),('GRAYSCALE_AUTOCONTRAST',ImageOps.autocontrast(crop.convert('L')).convert('RGB'))):
                readings=recognize(rendered)
                same=[b for b in readings if normalized(b['text'])==normalized(row['text'])]
                if len(same)!=1 or same[0]['confidence']<.95:continue
                hit=same[0];hx1,hy1,hx2,hy2=hit['bbox']
                cx=bounds[0]+(hx1+hx2)/4;cy=bounds[1]+(hy1+hy2)/4
                if not x1-height*.2<=cx<=x2+height*.2 or not y1-height*.2<=cy<=y2+height*.2:continue
                row['first_pass_confidence']=row['confidence']
                row['confidence']=max(row['confidence'],hit['confidence'])
                row['local_crop_verification']={'agreement':True,'confidence':hit['confidence'],'scale':2,
                                                'padding':[horizontal,vertical],'preprocessing':method}
                break
            if 'local_crop_verification' in row:break
    return rows


def main():
    if len(sys.argv)!=4:raise ValueError('UNSUPPORTED_FILE_CONTENT')
    root,path,mime=Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3]
    if root.is_symlink() or not (root/'PWOS_RUNTIME_READY.json').is_file():
        raise ValueError('LOCAL_RECOGNITION_FAILED')
    sys.path.insert(0,str(root))
    sys.path.insert(1,'/opt/pwos-pdf-runtime')
    # In addition to using only bundled models, reject accidental downloads or
    # network calls from any optional extraction dependency.
    import socket
    def forbidden(*args,**kwargs):raise RuntimeError('OFFLINE_EXTRACTION_NETWORK_FORBIDDEN')
    socket.create_connection=forbidden;socket.socket.connect=forbidden;socket.socket.connect_ex=forbidden
    import logging,warnings
    logging.disable(logging.CRITICAL);warnings.filterwarnings('ignore')
    from PIL import Image,ImageOps
    Image.MAX_IMAGE_PIXELS=40_000_000
    engine=None
    def ocr(image,detect=True):
        nonlocal engine
        if image.width*image.height>40_000_000:raise ValueError('DOCUMENT_TOO_COMPLEX')
        if engine is None:
            from rapidocr_onnxruntime import RapidOCR
            engine=RapidOCR(intra_op_num_threads=2,inter_op_num_threads=1,
                           text_score=0.5,max_side_len=2600,print_verbose=False)
        import numpy as np
        results,_=engine(np.array(image.convert('RGB'))[:,:,::-1].copy(),use_det=detect,use_cls=detect)
        rows=[]
        if not detect:
            return [{'text':text,'confidence':float(score),'bbox':[0,0,image.width,image.height]}
                    for text,score in results or []]
        for box,text,score in results or []:
            xs=[float(p[0]) for p in box];ys=[float(p[1]) for p in box]
            rows.append({'text':text,'bbox':[min(xs),min(ys),max(xs),max(ys)],'confidence':float(score)})
        if len(rows)>10000:raise ValueError('DOCUMENT_TOO_COMPLEX')
        return rows
    if mime.startswith('image/'):
        with Image.open(path) as image:
            if image.width*image.height>40_000_000:raise ValueError('DOCUMENT_TOO_COMPLEX')
            image=ImageOps.exif_transpose(image).convert('RGB')
            blocks=refine_blocks(image,ocr(image),lambda crop:ocr(crop,False))
        if not blocks:raise ValueError('NO_READABLE_TEXT')
        return {'kind':'IMAGE','pages':[{'text':'\n'.join(b['text'] for b in blocks),'blocks':blocks,'ocr':True}]}
    if mime=='application/pdf':
        import pypdfium2
        try:document=pypdfium2.PdfDocument(path)
        except Exception as exc:
            if 'password' in str(exc).lower():raise ValueError('DOCUMENT_PASSWORD_REQUIRED') from exc
            raise ValueError('UNSUPPORTED_FILE_CONTENT') from exc
        pages=[];size=0
        try:
            if not 0<len(document)<=100:raise ValueError('DOCUMENT_TOO_COMPLEX')
            for index in range(len(document)):
                page=document[index]
                try:
                    textpage=page.get_textpage()
                    try:
                        text=textpage.get_text_range().replace('\r\n','\n').replace('\r','\n')
                        blocks=[]
                        if len(text.strip())>=30:
                            count=textpage.count_rects()
                            if count>10000:raise ValueError('DOCUMENT_TOO_COMPLEX')
                            for rect_index in range(count):
                                left,bottom,right,top=textpage.get_rect(rect_index)
                                value=textpage.get_text_bounded(left,bottom,right,top).strip()
                                if value:blocks.append({'text':value,'bbox':[left,page.get_height()-top,right,page.get_height()-bottom],'confidence':1.0})
                    finally:textpage.close()
                    if len(text.strip())>=30:
                        item={'text':text,'blocks':blocks,'ocr':False}
                    else:
                        if len(document)>30:raise ValueError('DOCUMENT_TOO_COMPLEX')
                        if page.get_width()*page.get_height()*4>40_000_000:raise ValueError('DOCUMENT_TOO_COMPLEX')
                        bitmap=page.render(scale=2)
                        try:
                            image=bitmap.to_pil()
                            blocks=refine_blocks(image,ocr(image),lambda crop:ocr(crop,False))
                        finally:bitmap.close()
                        item={'text':'\n'.join(b['text'] for b in blocks),'blocks':blocks,'ocr':True}
                    size+=len(item['text'])
                    if size>2_000_000:raise ValueError('DOCUMENT_TOO_COMPLEX')
                    pages.append(item)
                finally:page.close()
        finally:document.close()
        if not any(p['text'].strip() for p in pages):raise ValueError('NO_READABLE_TEXT')
        return {'kind':'PDF','pages':pages}
    if mime=='application/vnd.ms-excel':
        import xlrd
        try:workbook=xlrd.open_workbook(path,on_demand=True)
        except Exception as exc:raise ValueError('UNSUPPORTED_FILE_CONTENT') from exc
        sheets=[];count=0
        try:
            if workbook.nsheets>20:raise ValueError('DOCUMENT_TOO_COMPLEX')
            for index in range(workbook.nsheets):
                sheet=workbook.sheet_by_index(index);rows=[]
                if sheet.nrows>20000 or sheet.ncols>80:raise ValueError('DOCUMENT_TOO_COMPLEX')
                for row in range(sheet.nrows):
                    values=[]
                    for col in range(sheet.ncols):
                        count+=1
                        if count>500000:raise ValueError('DOCUMENT_TOO_COMPLEX')
                        cell=sheet.cell(row,col)
                        value=cell.value
                        if cell.ctype==xlrd.XL_CELL_DATE:value=xlrd.xldate.xldate_as_datetime(value,workbook.datemode).isoformat(sep=' ')
                        elif cell.ctype==xlrd.XL_CELL_ERROR:raise ValueError('UNSUPPORTED_FILE_CONTENT')
                        elif cell.ctype==xlrd.XL_CELL_EMPTY:value=''
                        else:value=str(value)
                        if len(value)>20000:raise ValueError('DOCUMENT_TOO_COMPLEX')
                        values.append(value)
                    rows.append(values)
                sheets.append({'name':sheet.name,'rows':rows});workbook.unload_sheet(index)
        finally:workbook.release_resources()
        return {'kind':'TABLE','sheets':sheets}
    if mime=='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':
        import zipfile
        with zipfile.ZipFile(path) as z:
            total=0
            if len(z.namelist())>2000:raise ValueError('DOCUMENT_TOO_COMPLEX')
            for info in z.infolist():
                total+=info.file_size
                if total>100*1024*1024 or info.file_size>60*1024*1024:raise ValueError('DOCUMENT_TOO_COMPLEX')
                if ('externalLinks/' in info.filename or 'vbaProject' in info.filename):
                    raise ValueError('UNSUPPORTED_FILE_CONTENT')
        from openpyxl import load_workbook
        workbook=load_workbook(path,read_only=True,data_only=False,keep_links=False)
        sheets=[];count=0
        try:
            if len(workbook.worksheets)>20:raise ValueError('DOCUMENT_TOO_COMPLEX')
            for sheet in workbook.worksheets:
                rows=[]
                if sheet.max_row and sheet.max_row>20000:raise ValueError('DOCUMENT_TOO_COMPLEX')
                if sheet.max_column and sheet.max_column>80:raise ValueError('DOCUMENT_TOO_COMPLEX')
                for row in sheet.iter_rows():
                    values=[]
                    for cell in row:
                        count+=1
                        if count>500000:raise ValueError('DOCUMENT_TOO_COMPLEX')
                        if cell.data_type=='f':raise ValueError('SPREADSHEET_FORMULA_REQUIRES_VALUES')
                        value=cell.value
                        if value is None:value=''
                        elif hasattr(value,'isoformat'):value=value.isoformat(sep=' ') if hasattr(value,'hour') else value.isoformat()
                        else:value=str(value)
                        if len(value)>20000:raise ValueError('DOCUMENT_TOO_COMPLEX')
                        values.append(value)
                    rows.append(values)
                sheets.append({'name':sheet.title,'rows':rows})
        finally:workbook.close()
        return {'kind':'TABLE','sheets':sheets}
    raise ValueError('UNSUPPORTED_FILE_CONTENT')

if __name__=='__main__':
    try:
        data=main()
        print(json.dumps({'ok':True,'data':data},ensure_ascii=False,separators=(',',':')))
    except Exception as exc:
        allowed={'DOCUMENT_TOO_COMPLEX','DOCUMENT_PASSWORD_REQUIRED','SPREADSHEET_FORMULA_REQUIRES_VALUES',
                 'UNSUPPORTED_FILE_CONTENT','NO_READABLE_TEXT'}
        code=str(exc) if isinstance(exc,ValueError) and str(exc) in allowed else 'LOCAL_RECOGNITION_FAILED'
        print(json.dumps({'ok':False,'error':code}));raise SystemExit(1)
