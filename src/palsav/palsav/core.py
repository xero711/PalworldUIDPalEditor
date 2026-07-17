import logging
from palsav import setup_logging
from palsav.compressor import Compressor
from palsav.compressor.oozlib import OozLib
from palsav.compressor.zlib import Zlib
from palsav.compressor.enums import SaveType
logger = logging.getLogger(__name__)
compressor = Compressor()
oozlib = OozLib()
z_lib = Zlib()
def decompress_sav_to_gvas(data: bytes, debug: bool=False) -> tuple[bytes, int]:
    setup_logging(debug=debug, quiet=True)
    format = compressor.check_sav_format(data)
    if format is None:
        raise Exception('不明なセーブ形式です')
    match format:
        case SaveType.PLZ | SaveType.CNK:
            return z_lib.decompress(data)
        case SaveType.PLM:
            return oozlib.decompress(data)
        case _:
            raise Exception('不明なセーブ形式です')
def compress_gvas_to_sav(data: bytes, save_type: int, debug: bool=False) -> bytes:
    setup_logging(debug=debug, quiet=True)
    format = compressor.check_savtype_format(save_type)
    if format is None:
        raise Exception('不明なセーブ形式タイプです')
    match format:
        case SaveType.PLZ | SaveType.CNK:
            return z_lib.compress(data, save_type)
        case SaveType.PLM:
            return oozlib.compress(data, save_type)
