import platform
import sys

import pyseekdb


print("=" * 50)
print("SeekDB 实验0：环境检查")
print("=" * 50)

print("操作系统：", platform.system())
print("Python版本：", sys.version)
print("Python程序位置：", sys.executable)
print("pyseekdb位置：", pyseekdb.__file__)

print("=" * 50)
print("环境检查完成")
