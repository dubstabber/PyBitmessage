"""shutdown function"""

import os
import threading
import time

import queue

import state
from debug import logger
from helper_sql import sqlQuery, sqlStoredProcedure
from network import StoppableThread
from network.knownnodes import saveKnownNodes
from queues import (
    addressGeneratorQueue, objectProcessorQueue, UISignalQueue, workerQueue)


def doCleanShutdown():
    """
    Used to tell all the treads to finish work and exit.
    """
    state.shutdown = 1

    objectProcessorQueue.put(('checkShutdownVariable', 'no data'))
    for thread in threading.enumerate():
        if thread.is_alive() and isinstance(thread, StoppableThread):
            thread.stopThread()

    # From here on every step is best-effort. Exiting is the whole point of
    # this function, and it runs on a non-daemon thread dispatched from the
    # signal handler -- so any exception that escapes kills that thread
    # before os._exit(), leaves the non-daemon SQL thread holding the
    # interpreter open, and bitmessagemain's one-shot _shutdown_started
    # makes every later SIGTERM a no-op. The result is a daemon that
    # ignores SIGTERM forever and needs SIGKILL, which is this project's
    # signature failure and has now been shipped three times: the logging
    # deadlock, the Qt quit() refusal, and (during Phase 6 review) a
    # PermissionError from the directory fsync in paths.writeAtomically.
    try:
        _shutdownSteps()
    except Exception:  # pylint: disable=broad-exception-caught
        logger.critical(
            'Clean shutdown failed; exiting anyway', exc_info=True)
        if state.thisapp.daemon or not state.enableGUI:
            try:
                state.thisapp.cleanup()
            except Exception:  # pylint: disable=broad-exception-caught
                logger.critical('Could not remove the lock file',
                                exc_info=True)
            os._exit(1)  # pylint: disable=protected-access
        return

    if state.thisapp.daemon or not state.enableGUI:
        logger.info('Clean shutdown complete.')
        state.thisapp.cleanup()
        os._exit(0)  # pylint: disable=protected-access
    else:
        logger.info('Core shutdown complete.')
    for thread in threading.enumerate():
        logger.debug('Thread %s still running', thread.name)


def _shutdownSteps():
    """The best-effort half of :func:`doCleanShutdown`."""
    UISignalQueue.put((
        'updateStatusBar',
        'Saving the knownNodes list of peers to disk...'))
    logger.info('Saving knownNodes list of peers to disk')
    saveKnownNodes()
    logger.info('Done saving knownNodes list of peers to disk')
    UISignalQueue.put((
        'updateStatusBar',
        'Done saving the knownNodes list of peers to disk.'))
    logger.info('Flushing inventory in memory out to disk...')
    UISignalQueue.put((
        'updateStatusBar',
        'Flushing inventory in memory out to disk.'
        ' This should normally only take a second...'))
    state.Inventory.flush()

    # Verify that the objectProcessor has finished exiting. It should have
    # incremented the shutdown variable from 1 to 2. This must finish before
    # we command the sqlThread to exit.
    while state.shutdown == 1:
        time.sleep(.1)

    # Wait long enough to guarantee that any running proof of work worker
    # threads will check the shutdown variable and exit. If the main thread
    # closes before they do then they won't stop.
    time.sleep(.25)

    for thread in threading.enumerate():
        if (
                thread is not threading.current_thread()
                and isinstance(thread, StoppableThread)
                and thread.name != 'SQL'
        ):
            logger.debug("Waiting for thread %s", thread.name)
            thread.join()

    # This one last useless query will guarantee that the previous flush
    # committed and that the
    # objectProcessorThread committed before we close the program.
    sqlQuery('SELECT address FROM subscriptions')
    logger.info('Finished flushing inventory.')
    sqlStoredProcedure('exit')

    # flush queues
    for q in (
            workerQueue, UISignalQueue, addressGeneratorQueue,
            objectProcessorQueue):
        while True:
            try:
                q.get(False)
                q.task_done()
            except queue.Empty:
                break
