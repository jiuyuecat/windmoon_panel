import os
import threading
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment

EXCEL_DIR = os.path.dirname(os.path.abspath(__file__))
EXCEL_FILE = os.path.join(EXCEL_DIR, "答题记录.xlsx")

class ExcelRecorder:
    def __init__(self):
        self._lock = threading.Lock()
        self._init_excel()

    def _init_excel(self):
        if os.path.exists(EXCEL_FILE):
            self.wb = load_workbook(EXCEL_FILE)
            self.ws = self.wb.active
        else:
            self.wb = Workbook()
            self.ws = self.wb.active
            self.ws.title = "答题记录"
            headers = ["QQ", "是否通过", "分数"]
            for col, header in enumerate(headers, 1):
                cell = self.ws.cell(row=1, column=col, value=header)
                cell.font = Font(bold=True)
                cell.alignment = Alignment(horizontal='center')
            self.wb.save(EXCEL_FILE)

    def record(self, qq: str, passed: bool, score: int, answers: list):
        with self._lock:
            row = self._find_or_create_row(qq)
            self.ws.cell(row=row, column=1, value=str(qq))
            self.ws.cell(row=row, column=2, value="是" if passed else "否")
            self.ws.cell(row=row, column=3, value=score)

            for idx, (title, answer, pts) in enumerate(answers):
                col = idx + 4
                header_cell = self.ws.cell(row=1, column=col)
                if not header_cell.value:
                    header_cell.value = f"题目{idx + 1}"
                    header_cell.font = Font(bold=True)
                self.ws.cell(row=row, column=col, value=f"{title}: {answer}({pts}分)")

            self.wb.save(EXCEL_FILE)

    def _find_or_create_row(self, qq: str) -> int:
        qq_str = str(qq)
        for row in range(2, self.ws.max_row + 1):
            if str(self.ws.cell(row=row, column=1).value) == qq_str:
                return row
        return self.ws.max_row + 1

_recorder = None

def get_recorder():
    global _recorder
    if _recorder is None:
        _recorder = ExcelRecorder()
    return _recorder

def get_passed_qqs() -> set:
    """从答题记录读取已通过（是否通过=="是"）的 QQ 集合，用于重启后回灌内存状态。"""
    result = set()
    if not os.path.exists(EXCEL_FILE):
        return result
    try:
        wb = load_workbook(EXCEL_FILE, read_only=True)
        ws = wb.active
        for row_idx, row in enumerate(ws.iter_rows(values_only=True)):
            if row_idx == 0 or not row:
                continue
            if len(row) >= 2 and str(row[1]).strip() == "是":
                try:
                    result.add(int(str(row[0]).strip()))
                except (ValueError, TypeError):
                    pass
        wb.close()
    except Exception as e:
        # 不能静默：xlsx 损坏时这里返回空集合，init 的回灌会「看起来成功」，
        # 实际已通过名单全丢。模块内没有面板 logger，用 print 落到控制台留个痕。
        print(f"[quiz_system] 读取答题记录回灌已通过名单失败: {type(e).__name__}: {e}")
    return result