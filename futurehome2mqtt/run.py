import sys
import time

import pyfimptoha.client as fimp


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "help":
        print(
            'Usage: \n"python run.py" to fetch data from FIMP and push components to Home Assistant'
        )
    else:
        print('Starting service...')
        f = fimp.Client()

        while True:
            time.sleep(fimp.HEARTBEAT_SECONDS)
            f.heartbeat()
