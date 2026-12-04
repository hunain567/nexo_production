Customer files as received, with pictures removed (values, merged cells and sheets are kept).
Make one from a file attached on the site:

    ../../env/bin/python -c "import openpyxl,sys; wb=openpyxl.load_workbook(sys.argv[1], data_only=True); [setattr(ws,'_images',[]) for ws in wb.worksheets]; wb.save(sys.argv[2])" <file on site> <file here>
