from open223Builder.core.namespaces import S223, QUDTU, QUDTQK


svg_library = {
    S223.Junction: """
    <svg width="20" height="20" xmlns="http://www.w3.org/2000/svg">
        <circle cx="10" cy="10" r="10" fill="white" stroke="black" stroke-width="1"/>
    </svg>
    """,
    S223.Valve: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <path d="M 0, 10 L 0, 40 L 25, 25 Z" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 50, 10 L 50, 40 L 25, 25 Z" fill="white" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.TwoWayValve: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <path d="M 0, 10 L 0, 40 L 25, 25 Z" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 50, 10 L 50, 40 L 25, 25 Z" fill="white" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.ThreeWayValve: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
            <path d="M 0, 10 L 0, 40 L 25, 25 Z" fill="white" stroke="black" stroke-width="1"/>
            <path d="M 50, 10 L 50, 40 L 25, 25 Z" fill="white" stroke="black" stroke-width="1"/>
            <path d="M 10, 50 L 40, 50 L 25, 25 Z" fill="white" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.Pump: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
            <circle cx="25" cy="25" r="25" fill="white" stroke="black" stroke-width="1"/>
            <path d="M 25 0 L 50 25" stroke="black" stroke-width="1" fill="white"/>
            <path d="M 25 50 L 50 25" stroke="black" stroke-width="1" fill="white"/>
        </svg>
    """,
    S223.Boiler: """
        <svg
           width="50"
           height="80"
           version="1.1"
           id="svg2"
           sodipodi:docname="boiler.svg"
           inkscape:version="1.4 (86a8ad7, 2024-10-11)"
           xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
           xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
           xmlns="http://www.w3.org/2000/svg"
           xmlns:svg="http://www.w3.org/2000/svg">
          <defs
             id="defs2" />
          <sodipodi:namedview
             id="namedview2"
             pagecolor="#ffffff"
             bordercolor="#666666"
             borderopacity="1.0"
             inkscape:showpageshadow="2"
             inkscape:pageopacity="0.0"
             inkscape:pagecheckerboard="0"
             inkscape:deskcolor="#d1d1d1"
             showgrid="true"
             inkscape:zoom="8.15"
             inkscape:cx="15.337423"
             inkscape:cy="41.288344"
             inkscape:window-width="1920"
             inkscape:window-height="1017"
             inkscape:window-x="-8"
             inkscape:window-y="-8"
             inkscape:window-maximized="1"
             inkscape:current-layer="svg2">
            <inkscape:grid
               id="grid2"
               units="px"
               originx="0"
               originy="0"
               spacingx="1"
               spacingy="1"
               empcolor="#0099e5"
               empopacity="0.30196078"
               color="#0099e5"
               opacity="0.14901961"
               empspacing="5"
               enabled="true"
               visible="true" />
          </sodipodi:namedview>
          <g
             id="g31611"
             transform="matrix(2.3809472,0,0,2.3809472,60.714206,-250.80343)">
            <path
               style="fill:#ffffff;fill-opacity:1;stroke:#000000;stroke-width:1;stroke-linecap:square;stroke-miterlimit:4;stroke-dasharray:none;stroke-opacity:1"
               d="m -22.499998,135 c 0,4 4.999999,3.90667 7.499999,3.8889 2.499937,-0.0178 7.5000002,0.1111 7.5000002,-3.8889"
               id="path6724"
               sodipodi:nodetypes="csc" />
            <path
               style="fill:#ffffff;fill-opacity:1;stroke:#000000;stroke-width:1;stroke-linecap:square;stroke-miterlimit:4;stroke-dasharray:none;stroke-opacity:1"
               d="m -24.999999,110.5 c 0,-2.5 0,-5 10,-5 10.0000002,0 10.0000002,2.5 10.0000002,5 v 20 c 0,2.5 0,5 -10.0000002,5 -10,0 -10,-2.5 -10,-5 z"
               id="path5488"
               sodipodi:nodetypes="csssssc" />
            <path
               id="path5019"
               style="fill:#ffffff;stroke:#000000;stroke-width:0.94488;stroke-linecap:square"
               d="m -12.499999,113 a 2.5,2.5 0 0 1 -2.5,2.5 2.5,2.5 0 0 1 -2.5,-2.5 2.5,2.5 0 0 1 2.5,-2.5 2.5,2.5 0 0 1 2.5,2.5 z" />
            <path
               style="fill:none;fill-opacity:1;stroke:#000000;stroke-width:1;stroke-linecap:butt;stroke-miterlimit:4;stroke-dasharray:none;stroke-opacity:1"
               d="m -14.999999,113 1.5,-1.5"
               id="path7983"
               sodipodi:nodetypes="cc" />
            <g
               id="g9518"
               transform="translate(-5.9999988)"
               style="stroke-width:1;stroke-miterlimit:4;stroke-dasharray:none">
              <path
                 id="path8958"
                 style="display:inline;opacity:1;fill:none;stroke:#000000"
                 d="m -4,125 a 5,5 0 0 1 -5,5 5,5 0 0 1 -5,-5 5,5 0 0 1 5,-5 5,5 0 0 1 5,5 z" />
              <path
                 style="opacity:1;fill:#ac2b1c;fill-opacity:1;stroke:#000000;stroke-width:0.5;stroke-linecap:butt;stroke-linejoin:round;stroke-miterlimit:4;stroke-dasharray:none;stroke-opacity:1"
                 d="m -10.160875,128.77549 c 0,0 -1.750141,-1.27401 -1.831679,-2.6805 -0.137168,-2.36609 2.9262191,-4.86959 2.9262191,-4.86959 0,0 -0.446751,2.68051 0.4244131,3.70804 0.871164,1.02753 1.943367,-0.20104 1.943367,-0.20104 0,0 1.228565,1.38493 0.245713,2.76986 -0.982853,1.38493 -1.764666,1.38493 -1.764666,1.38493 0,0 0.335063,-0.53611 0.3574,-0.93818 0.02233,-0.40208 -0.3574,-0.75948 -0.3574,-0.75948 l -0.3619513,0.81884 c 0,0 -0.1182967,-0.0482 -0.4310217,-0.71832 -0.3127261,-0.67012 -0.2233761,-1.44077 -0.2233761,-1.44077 0,0 -0.9270091,0.96051 -1.0833711,1.63064 -0.156364,0.67012 0.156362,1.29557 0.156362,1.29557 z"
                 id="path9301"
                 sodipodi:nodetypes="cscscscsccscscc" />
            </g>
          </g>
        </svg>
    """,
    S223.Radiator: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
            <circle cx="25" cy="25" r="25" fill="white" stroke="black" stroke-width="1"/>
            <circle cx="25" cy="25" r="20" fill="white" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.Fan: """
    <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
      <circle
         cx="25"
         cy="25"
         r="25"
         fill="white"
         stroke="black"
         stroke-width="1"
        />
      <path
         d="M 10,5 48,15"
         stroke="#000000"
         stroke-width="1"
         fill="#ffffff"
         id="path1"
      />
      <path
         d="M 10,45 48,35"
         stroke="#000000"
         stroke-width="1"
         fill="#ffffff"
         id="path2" />
    </svg>
    """,
    S223.HeatingCoil: """
    <svg width="50" height="100" xmlns="http://www.w3.org/2000/svg">
          <rect
             style="fill:white;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
             id="rect1"
             width="50"
             height="100"
             x="0"
             y="0"
             ry="0" />
          <path
             style="fill:none;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
             d="M 50,0 0,100"
             id="path3" />
        </svg>
    """,
    S223.CoolingCoil: """
    <svg width="50" height="100" xmlns="http://www.w3.org/2000/svg">
        <rect
            style="fill:white;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
            id="rect1"
            width="50"
            height="100"
            x="0"
            y="0"
            ry="0" />
        <path
            style="fill:none;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
            d="M 50,100 0,0"
            id="path2" />
        <path
            style="fill:none;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
            d="M 50,0 0,100"
            id="path3" />
    </svg>
    """,
    S223.AirHeatExchanger: """
        <svg width="50" height="100" xmlns="http://www.w3.org/2000/svg">
            <rect
                style="fill:white;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
                id="rect1"
                width="50"
                height="100"
                x="0"
                y="0"
                ry="0" />
            <path
                style="fill:none;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
                d="M 50,100 0,0"
                id="path2" />
            <path
                style="fill:none;stroke:#000000;stroke-width:1;stroke-dasharray:none;stroke-opacity:1"
                d="M 50,5 5,100"
                id="path3" />
            <path
                style="fill:none;stroke:#000000;stroke-width:1;stroke-dasharray:none;stroke-opacity:1"
                d="M 45,0 0,95"
                id="path3-0"/>
        </svg>
    """,
    S223.Damper: """
        <svg width="25" height="50" xmlns="http://www.w3.org/2000/svg">
        <rect
        style="fill:white;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
        id="rect1"
        width="25"
        height="50"
        x="0"
        y="0"
        ry="0" />
        <path
        style="fill:none;stroke:#000000;stroke-width:1;stroke-dasharray:none;stroke-opacity:1"
        d="M 20,2.5 5,47.5"
        id="path3-0-0" />
        <circle
        style="fill:#000000;fill-opacity:1;stroke:none"
        id="path1"
        cx="12.5"
        cy="25"
        r="3" />
        </svg>
    """,
    S223.Filter: """
    <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
      <path
         d="M 25,50 V 0"
         stroke="#000000"
         stroke-width="1"
         fill="#ffffff"
         id="path2"
         style="stroke-dasharray:2,2;stroke-dashoffset:0" />
      <rect
         style="fill:none;stroke:#000000;stroke-width:1;stroke-dasharray:none;stroke-dashoffset:0;stroke-opacity:1"
         id="rect2"
         width="35.355335"
         height="35.355362"
         x="17.67767"
         y="-17.67767"
         transform="rotate(45)" />
    </svg>
    """,
    S223.TerminalUnit: """
    <svg width="25" height="50" xmlns="http://www.w3.org/2000/svg">
    <rect
      style="fill:white;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
      id="rect1"
      width="25"
      height="50"
      x="0"
      y="0"
      ry="0" />
    <path
      style="fill:none;stroke:#000000;stroke-width:1;stroke-dasharray:none;stroke-opacity:1"
      d="M 25,10 0,20"
      id="path3-0-0" />
    <path
      style="fill:none;stroke:#000000;stroke-width:1;stroke-dasharray:none;stroke-opacity:1"
      d="M 25,40 0,30"
      id="path3-0-0" />
    </svg>
    """,
    S223.SingleDuctTerminal: """
<svg width="25" height="50" xmlns="http://www.w3.org/2000/svg">
<rect
  style="fill:white;stroke:#000000;stroke-width:1;stroke-opacity:1;stroke-dasharray:none"
  id="rect1"
  width="25"
  height="50"
  x="0"
  y="0"
  ry="0" />
<path
  style="fill:none;stroke:#000000;stroke-width:1;stroke-dasharray:none;stroke-opacity:1"
  d="M 25,10 0,20"
  id="path3-0-0" />
<path
  style="fill:none;stroke:#000000;stroke-width:1;stroke-dasharray:none;stroke-opacity:1"
  d="M 25,40 0,30"
  id="path3-0-0" />
</svg>
""",
    S223.AirHandlingUnit: """
        <svg height="200" width="200" version="1.1" id="_x32_" xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" 
         viewBox="0 0 512 512"  xml:space="preserve">
    <style type="text/css">
        .st0{fill:#000000;}
    </style>
        <path class="st0" d="M176.713,229.639c5.603-16.892,16.465-31.389,30.628-41.571c-14.778-34.253-22.268-74.165-20.636-112.788
            c0.217-5.095-4.279-13.455-15.648-8.54c-22.522,9.728-42.142,24.48-59.949,40.872c-17.008,15.667-20.853,40.637-7.96,56.168
            C124.507,189.491,149.096,213.274,176.713,229.639z"/>
        <path class="st0" d="M290.516,179.908c22.286-29.938,53.094-56.375,87.366-74.264c4.534-2.367,9.52-10.436-0.435-17.843
            c-19.674-14.634-42.268-24.253-65.352-31.47c-22.086-6.909-45.623,2.249-52.623,21.198c-11.605,31.334-19.892,64.536-20.254,96.632
            C256.644,170.561,274.614,172.728,290.516,179.908z"/>
        <path class="st0" d="M412.281,169.754c-32.949,5.63-65.842,15.041-93.822,30.772c11.841,13.3,18.949,29.956,20.69,47.319
            c37.064,4.324,75.362,17.798,107.983,38.524c4.316,2.738,13.799,3.029,15.232-9.302c2.847-24.354-0.108-48.724-5.403-72.334
            C451.884,182.157,432.191,166.345,412.281,169.754z"/>
        <path class="st0" d="M335.287,282.361c-5.603,16.881-16.464,31.38-30.627,41.56c14.779,34.254,22.267,74.165,20.635,112.789
            c-0.217,5.095,4.28,13.455,15.667,8.54c22.504-9.729,42.142-24.48,59.93-40.872c17.008-15.667,20.853-40.637,7.96-56.168
            C387.511,322.508,362.904,298.717,335.287,282.361z"/>
        <path class="st0" d="M221.501,332.091c-22.267,29.93-53.075,56.367-87.348,74.264c-4.533,2.358-9.519,10.427,0.435,17.834
            c19.675,14.634,42.269,24.253,65.352,31.471c22.086,6.908,45.623-2.249,52.623-21.198c11.605-31.334,19.892-64.527,20.254-96.632
            C255.392,341.43,237.404,339.263,221.501,332.091z"/>
        <path class="st0" d="M172.85,264.146c-37.064-4.326-75.362-17.798-107.982-38.525c-4.316-2.738-13.8-3.028-15.233,9.303
            c-2.846,24.352,0.109,48.724,5.422,72.333c5.059,22.576,24.752,38.388,44.663,34.979c32.948-5.631,65.842-15.042,93.82-30.772
            C181.699,298.164,174.591,281.509,172.85,264.146z"/>
        <path class="st0" d="M255.991,195.503c-33.402,0-60.475,27.091-60.475,60.492c0,33.411,27.073,60.493,60.475,60.493
            c33.419,0,60.51-27.082,60.51-60.493C316.502,222.594,289.411,195.503,255.991,195.503z"/>
        <path class="st0" d="M463.017,0H49.001C21.928,0,0.005,21.932,0.005,48.987v414.016C0.005,490.059,21.928,512,49.001,512h414.016
            c27.055,0,48.978-21.941,48.978-48.996V48.987C511.995,21.932,490.073,0,463.017,0z M463.017,31.706
            c9.539,0,17.281,7.743,17.281,17.282c0,9.547-7.742,17.28-17.281,17.28c-9.556,0-17.299-7.734-17.299-17.28
            C445.718,39.448,453.461,31.706,463.017,31.706z M49.001,31.706c9.538,0,17.281,7.743,17.281,17.282
            c0,9.556-7.743,17.28-17.281,17.28c-9.556,0-17.299-7.724-17.299-17.28C31.702,39.448,39.445,31.706,49.001,31.706z
             M48.983,480.284c-9.538,0-17.281-7.734-17.281-17.281s7.743-17.281,17.281-17.281c9.556,0,17.299,7.734,17.299,17.281
            S58.539,480.284,48.983,480.284z M463.017,480.284c-9.556,0-17.299-7.734-17.299-17.281c0-9.538,7.743-17.281,17.299-17.281
            c9.539,0,17.281,7.743,17.281,17.281C480.298,472.55,472.556,480.284,463.017,480.284z M255.991,489.324
            c-128.855,0-233.32-104.466-233.32-233.33c0-128.854,104.466-233.319,233.32-233.319c128.873,0,233.338,104.465,233.338,233.319
            C489.329,384.858,384.864,489.324,255.991,489.324z"/>
    </svg>
    """,
    S223.TemperatureSensor: """
        <svg
           width="25"
           height="25"
           version="1.1">
          <defs id="defs1" />
          <circle
             cx="12.5"
             cy="12.5"
             r="12.5"
             fill="white"
             stroke="black"
             id="circle1" />
          <text
             xml:space="preserve"
             style="font-size:16.6667px;line-height:1.25;font-family:Arial;-inkscape-font-specification:Arial;text-align:center;text-anchor:middle"
             x="12.471516"
             y="18.465164"
             id="text1"><tspan
               id="tspan1"
               x="12.471516"
               y="18.465164"
               style="font-size:16.6667px">T</tspan></text>
        </svg>
    """,
}


# --- Additional symbols (added for the BOPTEST multizone_office_complex_air model) ---
def _letter_sensor_svg(letter: str) -> str:
    return f"""
        <svg width="25" height="25" version="1.1" xmlns="http://www.w3.org/2000/svg">
          <circle cx="12.5" cy="12.5" r="12" fill="white" stroke="black"/>
          <text x="12.5" y="18" style="font-size:15px;font-family:Arial;text-anchor:middle">{letter}</text>
        </svg>
    """


svg_library.update({
    S223.FlowSensor: _letter_sensor_svg("F"),
    S223.PressureSensor: _letter_sensor_svg("P"),
    S223.HumiditySensor: _letter_sensor_svg("H"),
    S223.ConcentrationSensor: _letter_sensor_svg("C"),
    S223.Chiller: """
        <svg width="80" height="80" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="79" height="79" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 0.5,40 L 79.5,40" stroke="black" stroke-width="1"/>
          <path d="M 10,20 L 25,12 L 40,20 L 55,12 L 70,20" fill="none" stroke="#2596be" stroke-width="2"/>
          <path d="M 10,60 L 25,52 L 40,60 L 55,52 L 70,60" fill="none" stroke="#4142e5" stroke-width="2"/>
          <text x="40" y="45" style="font-size:9px;font-family:Arial;text-anchor:middle">CH</text>
        </svg>
    """,
    S223.CoolingTower: """
        <svg width="60" height="60" xmlns="http://www.w3.org/2000/svg">
          <path d="M 10,59.5 L 50,59.5 L 44,10 L 16,10 Z" fill="white" stroke="black" stroke-width="1"/>
          <circle cx="30" cy="6" r="5" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 18,30 L 42,30 M 17,40 L 43,40" stroke="#2596be" stroke-width="1" stroke-dasharray="3,2"/>
        </svg>
    """,
    S223.ElectricResistanceElement: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 5,25 L 10,15 L 17,35 L 24,15 L 31,35 L 38,15 L 45,25" fill="none" stroke="#d74542" stroke-width="2"/>
        </svg>
    """,
})


# --- Additional symbols (added for the BOPTEST multizone_office_simple_air model) ---
svg_library.update({
    S223.Sensor: _letter_sensor_svg("S"),  # generic sensor (wind, irradiation, sky cover, ...)
    S223.HeatPump: """
        <svg width="80" height="100" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="79" height="99" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 0.5,50 L 79.5,50" stroke="black" stroke-width="1"/>
          <path d="M 10,25 L 25,17 L 40,25 L 55,17 L 70,25" fill="none" stroke="#d74542" stroke-width="2"/>
          <path d="M 10,75 L 25,67 L 40,75 L 55,67 L 70,75" fill="none" stroke="#abdbe3" stroke-width="2"/>
          <text x="40" y="55" style="font-size:9px;font-family:Arial;text-anchor:middle">HP</text>
        </svg>
    """,
})


# --- Additional symbols (common 223P equipment that had no symbol of its own) ---
# Conventions: white fill, black 1 px stroke, sizes in multiples of 25 px; flow from left (inlets)
# to right (outlets) so the ports derived from the 223P shapes (catalog.default_ports) fit the drawing.
def _box_letter_svg(text: str, size: int = 25) -> str:
    """Square with a letter: room devices with a setpoint (thermostat, humidistat), unlike round sensors."""
    font = 15 if len(text) == 1 else 10
    c = size / 2
    return f"""
        <svg width="{size}" height="{size}" version="1.1" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="{size - 1}" height="{size - 1}" rx="3" fill="white" stroke="black"/>
          <text x="{c}" y="{c + font * 0.36}" style="font-size:{font}px;font-family:Arial;text-anchor:middle">{text}</text>
        </svg>
    """


def _letter_sensor_svg_small(text: str) -> str:
    """Round sensor symbol with two letters."""
    return f"""
        <svg width="25" height="25" version="1.1" xmlns="http://www.w3.org/2000/svg">
          <circle cx="12.5" cy="12.5" r="12" fill="white" stroke="black"/>
          <text x="12.5" y="16.5" style="font-size:11px;font-family:Arial;text-anchor:middle">{text}</text>
        </svg>
    """


svg_library.update({
    # sensors: letter in a circle (subclasses inherit via resolve_svg)
    S223.OccupancySensor: _letter_sensor_svg("O"),
    S223.LightSensor: _letter_sensor_svg("L"),
    S223.ParticulateSensor: _letter_sensor_svg_small("PM"),
    S223.ElectricCurrentSensor: _letter_sensor_svg("I"),
    S223.VoltageSensor: _letter_sensor_svg("V"),
    # room devices / controls
    S223.Thermostat: _box_letter_svg("T"),
    S223.Humidistat: _box_letter_svg("H"),
    S223.Controller: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 0.5,12.5 L 49.5,12.5" stroke="black" stroke-width="1"/>
          <circle cx="7" cy="6.5" r="2" fill="#4caf50" stroke="none"/>
          <text x="25" y="35" style="font-size:12px;font-family:Arial;text-anchor:middle">DDC</text>
        </svg>
    """,
    S223.Actuator: """
        <svg width="25" height="25" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="24" height="16" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 12.5,16.5 L 12.5,25" stroke="black" stroke-width="1"/>
          <text x="12.5" y="13" style="font-size:12px;font-family:Arial;text-anchor:middle">M</text>
        </svg>
    """,
    # hydronic / air side
    S223.Coil: """
        <svg width="50" height="100" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="99" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 25,5 L 40,15 L 10,30 L 40,45 L 10,60 L 40,75 L 10,90 L 25,95" fill="none" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.HydronicHeatExchanger: """
        <svg width="50" height="75" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="74" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 0.5,25 L 8,25 L 14,18 L 22,32 L 30,18 L 38,32 L 42,25 L 49.5,25" fill="none" stroke="#d74542" stroke-width="1.5"/>
          <path d="M 0.5,50 L 8,50 L 14,43 L 22,57 L 30,43 L 38,57 L 42,50 L 49.5,50" fill="none" stroke="#2596be" stroke-width="1.5"/>
          <path d="M 4,37.5 L 46,37.5" stroke="black" stroke-width="1" stroke-dasharray="3,2"/>
        </svg>
    """,
    S223.Compressor: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <circle cx="25" cy="25" r="24.5" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 3,14 L 48,21 M 3,36 L 48,29" fill="none" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.Furnace: """
        <svg width="50" height="75" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="74" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 8,20 Q 14,14 20,20 T 32,20 T 44,20" fill="none" stroke="black" stroke-width="1"/>
          <path d="M 25,66 C 15,63 14,53 21,44 C 21,51 24,53 25,53 C 25,47 28,42 29,37 C 36,45 38,56 33,62 C 31,65 28,66 25,66 Z"
                fill="#d74542" stroke="black" stroke-width="0.5"/>
        </svg>
    """,
    S223.Humidifier: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 8,10 L 42,10" stroke="#2596be" stroke-width="2"/>
          <path d="M 13,18 C 9,26 9,31 13,31 C 17,31 17,26 13,18 Z M 25,26 C 21,34 21,39 25,39 C 29,39 29,34 25,26 Z M 37,18 C 33,26 33,31 37,31 C 41,31 41,26 37,18 Z"
                fill="#2596be" stroke="none"/>
        </svg>
    """,
    S223.FanCoilUnit: """
        <svg width="100" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="99" height="49" fill="white" stroke="black" stroke-width="1"/>
          <circle cx="25" cy="25" r="16" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 15,13 L 40,19 M 15,37 L 40,31" stroke="black" stroke-width="1"/>
          <rect x="55" y="7" width="35" height="36" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 90,7 L 55,43" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.FanPoweredTerminal: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 22,10 L 0.5,20 M 22,40 L 0.5,30" stroke="black" stroke-width="1"/>
          <circle cx="36" cy="25" r="10" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 30,17 L 45,21 M 30,33 L 45,29" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.ChilledBeam: """
        <svg width="100" height="25" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="99" height="24" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 0.5,12.5 L 10,12.5 L 15,5 L 25,20 L 35,5 L 45,20 L 55,5 L 65,20 L 75,5 L 85,20 L 90,12.5 L 99.5,12.5"
                fill="none" stroke="#4142e5" stroke-width="1.5"/>
        </svg>
    """,
    S223.RadiantHeater: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="20" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 5,8 L 15,14 L 5,20 L 15,26 L 5,32 L 15,38 L 5,44" fill="none" stroke="#d74542" stroke-width="1.5"/>
          <path d="M 26,12 Q 30,8 34,12 T 42,12 T 49,12 M 26,25 Q 30,21 34,25 T 42,25 T 49,25 M 26,38 Q 30,34 34,38 T 42,38 T 49,38"
                fill="none" stroke="#d74542" stroke-width="1"/>
        </svg>
    """,
    S223.ThermalEnergyStorageUnit: """
        <svg width="50" height="100" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="99" rx="15" ry="15" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 6,25 L 44,25" stroke="#d74542" stroke-width="2"/>
          <path d="M 6,50 L 44,50" stroke="#a0a0a0" stroke-width="1" stroke-dasharray="3,2"/>
          <path d="M 6,75 L 44,75" stroke="#2596be" stroke-width="2"/>
        </svg>
    """,
    # renewables / electrical
    S223.SolarThermalCollector: """
        <svg width="75" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="74" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 0.5,37.5 L 10,37.5 L 10,8 L 20,8 L 20,42 L 30,42 L 30,8 L 40,8 L 40,42 L 50,42 L 50,8 L 60,8 L 60,42 L 66,42 L 66,12.5 L 74.5,12.5"
                fill="none" stroke="#d74542" stroke-width="1.5"/>
        </svg>
    """,
    S223.PhotovoltaicModule: """
        <svg width="75" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="74" height="49" fill="#e8eef8" stroke="black" stroke-width="1"/>
          <path d="M 19,0.5 L 19,49.5 M 37.5,0.5 L 37.5,49.5 M 56,0.5 L 56,49.5 M 0.5,25 L 74.5,25" stroke="#4142e5" stroke-width="1"/>
          <path d="M 0.5,49.5 L 74.5,0.5" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.Battery: """
        <svg width="50" height="25" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="43" height="24" fill="white" stroke="black" stroke-width="1"/>
          <rect x="43.5" y="8" width="6" height="9" fill="black" stroke="black" stroke-width="1"/>
          <path d="M 8,12.5 L 16,12.5 M 12,8.5 L 12,16.5 M 28,12.5 L 36,12.5" stroke="black" stroke-width="1.5"/>
        </svg>
    """,
    S223.Motor: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <circle cx="25" cy="25" r="24.5" fill="white" stroke="black" stroke-width="1"/>
          <text x="25" y="30" style="font-size:20px;font-family:Arial;text-anchor:middle">M</text>
          <path d="M 18,38 Q 21.5,34 25,38 T 32,38" fill="none" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.VariableFrequencyDrive: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 0.5,49.5 L 49.5,0.5" stroke="black" stroke-width="1"/>
          <path d="M 6,14 Q 10,7 14,14 T 22,14" fill="none" stroke="black" stroke-width="1"/>
          <path d="M 28,37 Q 32,30 36,37 T 44,37" fill="none" stroke="black" stroke-width="1"/>
          <path d="M 28,44 L 44,30 M 44,30 L 39,31 M 44,30 L 43,35" fill="none" stroke="black" stroke-width="1"/>
        </svg>
    """,
    S223.ElectricityMeter: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="49" fill="white" stroke="black" stroke-width="1"/>
          <rect x="8" y="8" width="34" height="13" fill="white" stroke="black" stroke-width="1"/>
          <text x="25" y="38" style="font-size:12px;font-family:Arial;text-anchor:middle">kWh</text>
        </svg>
    """,
    S223.Luminaire: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <circle cx="25" cy="25" r="24.5" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 7.7,7.7 L 42.3,42.3 M 42.3,7.7 L 7.7,42.3" stroke="black" stroke-width="1"/>
        </svg>
    """,
    # building envelope
    S223.Window: """
        <svg width="25" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="24" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 10,0.5 L 10,49.5 M 15,0.5 L 15,49.5" stroke="#2596be" stroke-width="1"/>
        </svg>
    """,
    S223.Door: """
        <svg width="25" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="24" height="49" fill="white" stroke="black" stroke-width="1"/>
          <rect x="4" y="4" width="17" height="45.5" fill="white" stroke="black" stroke-width="1"/>
          <circle cx="17" cy="27" r="1.5" fill="black" stroke="none"/>
        </svg>
    """,
    S223.WindowShade: """
        <svg width="50" height="50" xmlns="http://www.w3.org/2000/svg">
          <rect x="0.5" y="0.5" width="49" height="49" fill="white" stroke="black" stroke-width="1"/>
          <path d="M 4,10 L 46,10 M 4,18 L 46,18 M 4,26 L 46,26 M 4,34 L 46,34 M 4,42 L 46,42" stroke="black" stroke-width="2"/>
          <path d="M 42,4 L 42,46" stroke="#808080" stroke-width="0.75"/>
        </svg>
    """,
})

connectable_library = {
    'Connectable': {
        'Equipment': {
            'Valve': {
                'TwoWayValve': S223.TwoWayValve,
                'ThreeWayValve': S223.ThreeWayValve,
            },
            'Pump': S223.Pump,
            'Boiler': S223.Boiler,
            'Chiller': S223.Chiller,
            'CoolingTower': S223.CoolingTower,
            'ElectricResistanceElement': S223.ElectricResistanceElement,
            'HeatPump': S223.HeatPump,
            'Radiator': S223.Radiator,
            'Fan': S223.Fan,
            'HeatingCoil': S223.HeatingCoil,
            'CoolingCoil': S223.CoolingCoil,
            'AirHeatExchanger': S223.AirHeatExchanger,
            'Damper': S223.Damper,
            'Filter': S223.Filter,
            'Sensor': {
                'TemperatureSensor': S223.TemperatureSensor,
                'PressureSensor': S223.PressureSensor,
                'OccupancySensor': S223.OccupancySensor,
                'FlowSensor': S223.FlowSensor,
                'HumiditySensor': S223.HumiditySensor,
                'ConcentrationSensor': S223.ConcentrationSensor,
                'Sensor': S223.Sensor,
            },
        },
        'Junction': S223.Junction,
        'DomainSpace': S223.DomainSpace,
    },
    'PhysicalSpace': S223.PhysicalSpace,
}

port_library = {
    S223.Boiler: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.3, 1)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (0.7, 1)},
    ],
    S223.Equipment: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 0.5)},
    ],
    S223.TwoWayValve: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 0.5)},
    ],
    S223.Junction: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.5, 1)},
    ],
    S223.TemperatureSensor: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 0.5)},
    ],
    S223.ThreeWayValve: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 0.5)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.5, 1)},
    ],
    S223.Pump: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 0.5)},
    ],
    S223.Radiator: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 0.5)},
    ],
    S223.Fan: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
    ],
    S223.Coil: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (0.3, 1)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.7, 1)},
    ],
    S223.HeatingCoil: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (0.3, 1)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.7, 1)},
    ],
    S223.CoolingCoil: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Water-ChilledWater'], 'position': (0.3, 1)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.7, 1)},
    ],
    S223.AirHeatExchanger: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.7)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.3)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.3)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.7)},
    ],
    S223.Damper: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
    ],
    S223.Filter: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
    ],
    S223.Chiller: [  # evaporator (chilled water) bottom, condenser (condenser water) top
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Water-ChilledWater'], 'position': (1, 0.75)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Water-ChilledWater'], 'position': (1, 0.25)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.25)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.75)},
    ],
    S223.CoolingTower: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.2, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.8, 0.5)},
    ],
    S223.ElectricResistanceElement: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Electricity-AC'], 'position': (0.5, 0)},
    ],
    S223.HeatPump: [  # air-to-water: hot water supply (top) and return (bottom) on the right side
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (1, 0.25)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (1, 0.75)},
    ],
    # symbols where the ports derived from the 223P shapes (left/right/bottom) would not fit the drawing
    S223.FanCoilUnit: [  # air through, coil water connections below the coil block
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.6, 1)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.85, 1)},
    ],
    S223.HydronicHeatExchanger: [  # heating case: primary (red line) top, secondary (blue line) bottom
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (0, 1 / 3)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 1 / 3)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 2 / 3)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (1, 2 / 3)},
    ],
    S223.Humidifier: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0.5, 1)},
    ],
    S223.ThermalEnergyStorageUnit: [  # buffer tank: charging loop left, discharging loop right
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (0, 0.25)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.75)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (1, 0.25)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (1, 0.75)},
    ],
    S223.SolarThermalCollector: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['EM-Light'], 'position': (0.5, 0)},
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Fluid-Water'], 'position': (0, 0.75)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Water-HotWater'], 'position': (1, 0.25)},
    ],
    S223.PhotovoltaicModule: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['EM-Light'], 'position': (0.5, 0)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['Electricity-DC'], 'position': (1, 0.5)},
    ],
    S223.Battery: [
        {'type_uri': S223.BidirectionalConnectionPoint, 'medium': S223['Electricity-DC'], 'position': (1, 0.5)},
    ],
    S223.Luminaire: [
        {'type_uri': S223.InletConnectionPoint, 'medium': S223['Electricity-AC'], 'position': (0.5, 0)},
        {'type_uri': S223.OutletConnectionPoint, 'medium': S223['EM-Light'], 'position': (0.5, 1)},
    ],
    S223.Door: [  # one side per room
        {'type_uri': S223.BidirectionalConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (0, 0.5)},
        {'type_uri': S223.BidirectionalConnectionPoint, 'medium': S223['Fluid-Air'], 'position': (1, 0.5)},
    ],
}

connection_point_library: dict = {
    S223.InletConnectionPoint: {},
    S223.OutletConnectionPoint: {},
    S223.BidirectionalConnectionPoint: {},
}

connection_library: dict = {
    S223.Connection: {
        'width': 5,
    },
    S223.Pipe: {
        'width': 5,
    },
    S223.Duct: {
        'width': 8,
    },
    S223.Conductor: {
        'width': 2,
    },
}

medium_library = {
    None: {
        'color': (200, 200, 200),
        'size': 5,
        'width': 2,
    },
    S223['Fluid-Water']: {
        'color': (37, 150, 190),
        'size': 5,
        'width': 2,
        'connection_type': S223.Pipe,
    },
    S223['Fluid-Air']: {
        'color': (171, 219, 227),
        'size': 5,
        'width': 2,
        'connection_type': S223.Duct,
    },
    S223['Water-ChilledWater']: {
        'color': (65, 66, 229),
        'size': 5,
        'width': 2,
        'connection_type': S223.Pipe,
    },
    S223['Water-HotWater']: {
        'color': (215, 69, 66),
        'size': 5,
        'width': 2,
        'connection_type': S223.Pipe,
    },
    S223['Electricity-AC']: {
        'color': (240, 190, 40),
        'size': 5,
        'width': 2,
        'connection_type': S223.Conductor,
    },
    S223['Electricity-DC']: {
        'color': (240, 190, 40),
        'size': 5,
        'width': 2,
        'connection_type': S223.Conductor,
    },
    S223['Constituent-Electricity']: {
        'color': (240, 190, 40),
        'size': 5,
        'width': 2,
        'connection_type': S223.Conductor,
    },
    S223['EM-Light']: {
        'color': (250, 220, 90),
        'size': 5,
        'width': 2,
        'connection_type': S223.Connection,
    },
}

# Pipes and ducts with s223:hasRole Role-Supply / Role-Return get a role color instead of the
# medium color, so supply and return lines can be told apart. Key: (network, role); network is
# 'water' (pipe / Fluid-Water and its kinds) or 'air' (duct / Fluid-Air and its kinds).
role_color_library = {
    ('water', S223['Role-Supply']): (215, 40, 40),    # red
    ('water', S223['Role-Return']): (40, 90, 215),    # blue
    ('air', S223['Role-Supply']): (40, 165, 75),      # green
    ('air', S223['Role-Return']): (235, 125, 20),     # orange
}


def connection_network(medium, type_uri):
    """'water', 'air' or None: the medium decides, else the connection class (Pipe / Duct)."""
    from open223Builder.core.media import medium_ancestors
    ancestors = medium_ancestors(medium)
    if 'Fluid-Water' in ancestors:
        return 'water'
    if 'Fluid-Air' in ancestors:
        return 'air'
    if type_uri == S223.Pipe:
        return 'water'
    if type_uri == S223.Duct:
        return 'air'
    return None


def role_color(medium, type_uri, role):
    """RGB for a supply/return pipe or duct, else None."""
    if role is None or type_uri not in (S223.Pipe, S223.Duct):
        return None
    return role_color_library.get((connection_network(medium, type_uri), role))


def connection_color(medium, type_uri, role=None) -> tuple:
    """RGB of a connection: role color for supply/return pipes and ducts, else the medium color."""
    color = role_color(medium, type_uri, role)
    if color is not None:
        return color
    entry = medium_library.get(medium) or medium_library[None]
    return entry.get('color') or (200, 200, 200)


qudt_units = {
    "Degree Celsius": QUDTU.DEG_C,
    "Percent": QUDTU.PERCENT,
    "Pascal": QUDTU.PA,
    "Watt": QUDTU.W,
    # Add more
}

qudt_quantity_kinds = {
    "Temperature": QUDTQK.Temperature,
    "Relative Humidity": QUDTQK.RelativeHumidity,
    "Pressure": QUDTQK.Pressure,
    "Power": QUDTQK.Power,
    # Add more
}



# Look of DomainSpaces / Zones per s223 domain: (RGB color, short name)
domain_styles = {
    S223['Domain-HVAC']: ((52, 120, 200), 'HVAC'),
    S223['Domain-Lighting']: ((225, 175, 20), 'Lighting'),
    S223['Domain-Electrical']: ((230, 120, 30), 'Electrical'),
    S223['Domain-Plumbing']: ((30, 150, 150), 'Plumbing'),
    S223['Domain-Occupancy']: ((140, 90, 190), 'Occupancy'),
    S223['Domain-Refrigeration']: ((60, 180, 220), 'Refrigeration'),
    S223['Domain-FireProtection']: ((210, 50, 50), 'Fire Protection'),
    S223['Domain-Networking']: ((90, 110, 140), 'Networking'),
    S223['Domain-PhysicalSecurity']: ((80, 80, 80), 'Security'),
    S223['Domain-ConveyanceSystems']: ((140, 100, 60), 'Conveyance'),
}
NO_DOMAIN_STYLE = ((150, 150, 150), 'no domain')

# Medium suggested for new connection points on a DomainSpace of a domain
domain_default_media = {
    S223['Domain-HVAC']: S223['Fluid-Air'],
    S223['Domain-Lighting']: S223['EM-Light'],
    S223['Domain-Electrical']: S223['Constituent-Electricity'],
    S223['Domain-Plumbing']: S223['Fluid-Water'],
    S223['Domain-Refrigeration']: S223['Fluid-Air'],
}
