"""govportal: rebuilt private APIs of Indian government portals.

Each sub-package wraps one portal:

- :mod:`govportal.ecourts` - district courts on services.ecourts.gov.in
- :mod:`govportal.gst` - taxpayer search on services.gst.gov.in
- :mod:`govportal.nclat` - judgments on nclat.nic.in
- :mod:`govportal.har` - tool that maps a portal's API from a DevTools HAR capture
- :mod:`govportal.api` - AWS Lambda handler exposing all of the above over HTTP
"""

__version__ = "0.1.0"
