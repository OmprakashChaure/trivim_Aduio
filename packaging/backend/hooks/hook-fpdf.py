"""fpdf2 is LGPL: kept as plain source files beside the program so that anyone can replace it."""
from PyInstaller.utils.hooks import collect_data_files

module_collection_mode = "py"
datas = collect_data_files("fpdf")
