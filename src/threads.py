"""
PyBitmessage does various tasks in separate threads. Most of them inherit
from `.network.StoppableThread`. There are `addressGenerator` for
addresses generation, `objectProcessor` for processing the network objects
passed minimal validation, `singleCleaner` to periodically clean various
internal storages (like inventory and knownnodes) and do forced garbage
collection, `singleWorker` for doing PoW, `sqlThread` for querying sqlite
database.

There are also other threads in the `.network` package.

:func:`set_thread_name` is defined here for the threads that don't inherit from
:class:`.network.StoppableThread`
"""

import threading

from class_addressGenerator import addressGenerator
from class_objectProcessor import objectProcessor
from class_singleCleaner import singleCleaner
from class_singleWorker import singleWorker
from class_sqlThread import sqlThread


def set_thread_name(name):
    """Set the thread name (OS-visible since Python 3.14).

    Python 3.14 propagates ``Thread.name`` to the OS thread name both at
    thread start and on assignment (gh-59705), which is everything the
    optional ``python_prctl`` dependency used to provide.
    """
    threading.current_thread().name = name


printLock = threading.Lock()

__all__ = [
    "addressGenerator", "objectProcessor", "singleCleaner", "singleWorker",
    "sqlThread", "printLock"
]
