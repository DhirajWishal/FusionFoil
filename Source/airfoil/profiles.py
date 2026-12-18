"""Sample normalized NACA and MH 60 airfoil profiles using standard Python."""

from bisect import bisect_right
import math


CUSTOM = "Custom NACA 4-digit"
PROFILES = (
    "NACA 0006", "NACA 0009", "NACA 0012", "NACA 0015", "NACA 0018",
    "NACA 1408", "NACA 2412", "NACA 2415", "NACA 4412", "NACA 4415",
    "MH 60", CUSTOM,
)


# Martin Hepperle's MH 60 section, UIUC Airfoil Coordinates Database.
# https://m-selig.ae.illinois.edu/ads/coord/mh60.dat
MH60 = """
1.00000000  0.00000000
0.99666580 -0.00010721
0.98657699 -0.00021857
0.96985338  0.00016906
0.94694030  0.00139128
0.91831569  0.00361553
0.88456977  0.00701751
0.84646618  0.01162313
0.80476307  0.01726953
0.76017397  0.02372635
0.71339610  0.03070281
0.66509436  0.03783692
0.61580456  0.04470067
0.56592867  0.05096619
0.51585200  0.05640144
0.46593824  0.06087194
0.41660837  0.06433255
0.36833791  0.06674160
0.32159784  0.06804728
0.27685111  0.06819799
0.23450489  0.06712378
0.19489756  0.06480794
0.15834304  0.06127542
0.12511624  0.05659207
0.09547170  0.05085765
0.06963185  0.04419104
0.04775994  0.03671156
0.02991067  0.02861875
0.01614537  0.02022454
0.00650380  0.01192520
0.00155861  0.00520084
0.00063331  0.00307449
0.00010922  0.00111324
0.00000058 -0.00007665
0.00014333 -0.00112647
0.00061755 -0.00210560
0.00141059 -0.00311039
0.00306610 -0.00465456
0.00522627 -0.00623727
0.00629135 -0.00692140
0.01755374 -0.01218235
0.03382614 -0.01721270
0.05485182 -0.02179248
0.08041207 -0.02573528
0.11030623 -0.02887570
0.14435698 -0.03112840
0.18232147 -0.03248771
0.22391347 -0.03299586
0.26875457 -0.03275882
0.31638866 -0.03186979
0.36631877 -0.03043106
0.41801505 -0.02855000
0.47089651 -0.02636136
0.52434002 -0.02397326
0.57770187 -0.02149393
0.63032585 -0.01899669
0.68156522 -0.01655011
0.73078910 -0.01419344
0.77739590 -0.01196792
0.82081805 -0.00989681
0.86051691 -0.00801475
0.89599003 -0.00632325
0.92679048 -0.00482388
0.95253024 -0.00349330
0.97288501 -0.00230894
0.98765801 -0.00120259
0.99681811 -0.00032621
1.00000000  0.00000000
"""


def mh60_surfaces():
    rows = [tuple(map(float, line.split())) for line in MH60.strip().splitlines()]
    nose = min(range(len(rows)), key=lambda index: rows[index][0])
    x0, y0 = rows[nose]
    dx, dy = 1.0 - x0, -y0
    scale = dx * dx + dy * dy

    def normalize(rows):
        return [
            (math.sqrt(max(0.0, ((x - x0) * dx + (y - y0) * dy) / scale)),
             ((y - y0) * dx - (x - x0) * dy) / scale)
            for x, y in rows
        ]

    return normalize(rows[nose::-1]), normalize(rows[nose:])


MH60_SURFACES = mh60_surfaces()


def interpolate_surface(surface, x):
    # Interpolate in sqrt(x/c) to resolve the nearly vertical nose.
    u = math.sqrt(x)
    index = min(bisect_right(surface, (u, math.inf)) - 1, len(surface) - 2)
    x0, y0 = surface[index]
    x1, y1 = surface[index + 1]
    width = x1 - x0
    slope = (y1 - y0) / width
    left_slope = right_slope = slope
    if index:
        x_prev, y_prev = surface[index - 1]
        left_slope = limited_slope((y0 - y_prev) / (x0 - x_prev), slope)
    if index + 2 < len(surface):
        x_next, y_next = surface[index + 2]
        right_slope = limited_slope(slope, (y_next - y1) / (x_next - x1))
    fraction = (u - x0) / width
    complement = 1.0 - fraction
    return (complement ** 2 * ((1.0 + 2.0 * fraction) * y0
                              + fraction * width * left_slope)
            + fraction ** 2 * ((3.0 - 2.0 * fraction) * y1
                               - complement * width * right_slope))


def limited_slope(left, right):
    return 2.0 * left * right / (left + right) if left * right > 0.0 else 0.0


def section_point(profile, x, upper):
    if x == 0.0 or x == 1.0:
        return x, 0.0
    if profile == "MH 60":
        return x, interpolate_surface(MH60_SURFACES[0 if upper else 1], x)

    # NACA 4-digit mean line and thickness, using the closed trailing edge.
    camber, location = int(profile[0]) / 100.0, int(profile[1]) / 10.0
    thickness = int(profile[2:]) / 100.0
    mean_y = angle = 0.0
    if camber:
        span = location if x < location else 1.0 - location
        mean_y = camber * x * (2.0 * location - x) / span ** 2
        if x >= location:
            mean_y += camber * (1.0 - 2.0 * location) / span ** 2
        angle = math.atan(2.0 * camber * (location - x) / span ** 2)
    half = 5.0 * thickness * (0.2969 * math.sqrt(x) - 0.1260 * x
                              - 0.3516 * x ** 2 + 0.2843 * x ** 3 - 0.1036 * x ** 4)
    side = half if upper else -half
    return x - side * math.sin(angle), mean_y + side * math.cos(angle)


def section_outline(profile, count, flipped):
    first = count // 2
    last = count - first

    def point(x, upper):
        x, y = section_point(profile, x, upper != flipped)
        return x, -y if flipped else y

    points = [
        point((1.0 + math.cos(math.pi * index / first)) / 2.0, True)
        for index in range(first)
    ]
    points += [
        point((1.0 - math.cos(math.pi * index / last)) / 2.0, False)
        for index in range(last + 1)
    ]
    return points, first
