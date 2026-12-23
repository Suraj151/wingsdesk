"""Preview should use the available editor width even after resizing."""
import base64
from pathlib import Path
import sys
from live_harness import LiveRoom, ROOT, open_file
from panel_tools import Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested
from wingsdesk.server import workspaces

with LiveRoom(1440, 860) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = nested(room.tmp)
    path = "apps/firmware/README.md"
    (folder / path).write_text("""# Weather station firmware

The station samples temperature and humidity once a minute. A local buffer keeps readings available while the radio is offline.

## Board connections

| Component | Interface | Connection | Notes |
| --- | --- | --- | --- |
| Temperature sensor | I²C | SDA and SCL | Use the default bus address |
| Status indicator | GPIO | Pin 13 | Flashes once per sample |
| Serial monitor | USB | 115200 baud | Prints a timestamp with each reading |

## Check the sensor before deployment

1. Connect the development board over USB.
2. Run the local sensor check.
3. Compare three consecutive readings with the reference thermometer.

```sh
python tools/check_sensor.py --port /dev/ttyUSB0 --samples 3
```

## Sample format

The receiver stores one record per line. Timestamps are in UTC.
""")
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    desk.click('#side-workspace .side-name')
    open_file(room, path)
    desk.click((".workspace-window button", "Preview"))
    wait("!!document.querySelector('.workspace-preview table')", "rendered preview")
    js("window.originalPane=document.querySelector('.workspace-preview')")
    for folded in (True, False, True, False):
        desk.click('#side-rail-toggle')
        assert js("document.body.classList.contains('side-folded')") == folded
        assert js("originalPane.isConnected && originalPane.checkVisibility({visibilityProperty: true}) && originalPane.querySelector('table') !== null")
        if folded and sys.argv[1:2] == ['--folded-shot']:
            Path(sys.argv[2]).write_bytes(base64.b64decode(room.call('Page.captureScreenshot', format='png')['data']))
    for width in (1440, 960, 1920, 1280):
        room.call("Emulation.setDeviceMetricsOverride", width=width, height=860, deviceScaleFactor=1, mobile=False)
        wait(f"innerWidth === {width}", "viewport")
        dims = js("""(() => {
            const p=document.querySelector('.workspace-preview'), a=p.querySelector('article'), s=getComputedStyle(p);
            return [p.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight), a.offsetWidth, p.scrollWidth-p.clientWidth];
        })()""")
        print(width, dims)
        assert dims[0] > 0 and abs(dims[0]-dims[1]) <= 1 and dims[2] <= 1, dims
        if width == 1440 and sys.argv[1:2] == ['--shot']:
            Path(sys.argv[2]).write_bytes(base64.b64decode(room.call('Page.captureScreenshot', format='png')['data']))
    room.call("Emulation.setDeviceMetricsOverride", width=1280, height=540, deviceScaleFactor=1, mobile=False)
    js("originalPane.scrollTop=90")
    assert js("originalPane.scrollTop") == 90
    for _ in range(2):
        desk.click('#side-rail-toggle')
        assert js("originalPane.isConnected && originalPane.scrollTop===90")
    assert not js('__errors.length'), js('__errors')
