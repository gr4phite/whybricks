import sys

from whybricks.hub import guard
from whybricks.python import completion_worker

if sys.argv[1:] == [guard.OPTION]:
    guard.main()
else:
    completion_worker.main()
