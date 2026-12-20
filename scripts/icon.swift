import AppKit

// Great stellated dodecahedron (Kepler, Harmonices Mundi, 1619) rendered as a 3D solid:
// twenty extended points, each the apex of a pyramid over its neighbour ring, over a
// darker dodecahedral core. Facets are depth-sorted and shaded by their true normals.
typealias V = (x: Double, y: Double, z: Double)
func sub(_ a: V, _ b: V) -> V { (a.x - b.x, a.y - b.y, a.z - b.z) }
func dot(_ a: V, _ b: V) -> Double { a.x * b.x + a.y * b.y + a.z * b.z }
func cross(_ a: V, _ b: V) -> V { (a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x) }
func len(_ a: V) -> Double { sqrt(dot(a, a)) }
func norm(_ a: V) -> V { let l = len(a); return (a.x / l, a.y / l, a.z / l) }
func scaled(_ a: V, _ s: Double) -> V { (a.x * s, a.y * s, a.z * s) }

let phi = (1 + sqrt(5)) / 2
// Regular dodecahedron vertices (the twenty points of the great stellated dodecahedron).
var dodeca: [V] = []
for sx in [-1.0, 1.0] { for sy in [-1.0, 1.0] { for sz in [-1.0, 1.0] { dodeca.append((sx, sy, sz)) } } }
for a in [-1.0, 1.0] { for b in [-1.0, 1.0] {
    dodeca.append((0, a * phi, b / phi))
    dodeca.append((a / phi, 0, b * phi))
    dodeca.append((a * phi, b / phi, 0))
} }
let units = dodeca.map(norm)
let coreR = len(dodeca[0])
func tipPoint(_ i: Int, _ scale: Double) -> V { scaled(units[i], coreR * scale) }

// Generic viewpoint between a face axis and a vertex axis: clearly three-dimensional.
let viewDir = norm((1, 2, phi + 1))
let uAxis = norm(cross((1, 0, 0), viewDir))
let vAxis = cross(viewDir, uAxis)
let spin = 0.45
let cs = cos(spin), sn = sin(spin)
func proj(_ p: V) -> (x: Double, y: Double, z: Double) {
    let x = dot(p, uAxis), y = dot(p, vAxis)
    return (x * cs - y * sn, x * sn + y * cs, dot(p, viewDir))
}
let lightDir = norm((viewDir.x + 0.45 * uAxis.x + 0.3 * vAxis.x,
                     viewDir.y + 0.45 * uAxis.y + 0.3 * vAxis.y,
                     viewDir.z + 0.45 * uAxis.z + 0.3 * vAxis.z))

// Core faces (pentagons) for the body underneath the spikes.
var faceNormals: [V] = []
for a in [-1.0, 1.0] { for b in [-1.0, 1.0] {
    faceNormals.append(norm((0, a, b * phi)))
    faceNormals.append(norm((a, b * phi, 0)))
    faceNormals.append(norm((a * phi, 0, b)))
} }
struct CoreFace { let indices: [Int]; let center: V }
var coreFaces: [CoreFace] = []
for n in faceNormals {
    let scores = dodeca.map { dot($0, n) }
    let top = scores.max()!
    let idx = dodeca.indices.filter { abs(scores[$0] - top) < 1e-9 }
    guard idx.count == 5 else { continue }
    let c: V = (idx.reduce(0.0) { $0 + dodeca[$1].x } / 5,
                idx.reduce(0.0) { $0 + dodeca[$1].y } / 5,
                idx.reduce(0.0) { $0 + dodeca[$1].z } / 5)
    coreFaces.append(CoreFace(indices: idx, center: c))
}

// Spike rings: for each point, its six second-neighbours ordered around its axis.
func ring(around i: Int) -> [Int] {
    let byDistance = dodeca.indices.filter { $0 != i }.sorted { len(sub(units[$0], units[i])) < len(sub(units[$1], units[i])) }
    let ringIdx = Array(byDistance.dropFirst(3).prefix(6))
    let axis = units[i]
    let seed: V = abs(axis.z) < 0.9 ? (0, 0, 1) : (1, 0, 0)
    let t1 = norm(cross(axis, seed)), t2 = cross(axis, t1)
    return ringIdx.sorted {
        atan2(dot(sub(units[$0], axis), t2), dot(sub(units[$0], axis), t1)) <
        atan2(dot(sub(units[$1], axis), t2), dot(sub(units[$1], axis), t1))
    }
}
let rings = dodeca.indices.map(ring(around:))
let maxRadius = dodeca.indices.map { let q = proj(tipPoint($0, 2.05)); return sqrt(q.x * q.x + q.y * q.y) }.max()!

func point(_ p: V) -> NSPoint {
    let q = proj(p), s = 37 / maxRadius
    return NSPoint(x: 50 + q.x * s, y: 50 + q.y * s)
}

func polyhedron(in ctx: CGContext, filled: Bool) {
    struct Tri { let a: V, b: V, c: V; let depth: Double; let facing: Double; let spike: Bool }
    var tris: [Tri] = []
    func addTri(_ a: V, _ b: V, _ c: V, spike: Bool) {
        var n = norm(cross(sub(b, a), sub(c, a)))
        let centroid = ((a.x + b.x + c.x) / 3, (a.y + b.y + c.y) / 3, (a.z + b.z + c.z) / 3)
        if dot(n, centroid) < 0 { n = (-n.x, -n.y, -n.z) }
        tris.append(Tri(a: a, b: b, c: c, depth: (proj(a).z + proj(b).z + proj(c).z) / 3,
                        facing: dot(n, lightDir), spike: spike))
    }
    for face in coreFaces {
        for i in 0..<5 { addTri(face.center, dodeca[face.indices[i]], dodeca[face.indices[(i + 1) % 5]], spike: false) }
    }
    for i in dodeca.indices {
        let apex = tipPoint(i, 2.05)
        let base = rings[i].map { tipPoint($0, 1.02) }
        for k in base.indices { addTri(apex, base[k], base[(k + 1) % base.count], spike: true) }
    }
    tris.sort { $0.depth < $1.depth }
    let dark = (r: 0.20, g: 0.23, b: 0.27), steel = (r: 0.72, g: 0.75, b: 0.80)
    let deepOrange = (r: 0.82, g: 0.33, b: 0.04), hotOrange = (r: 1.0, g: 0.56, b: 0.16)
    for tri in tris {
        let path = NSBezierPath()
        path.move(to: point(tri.a)); path.line(to: point(tri.b)); path.line(to: point(tri.c)); path.close()
        if filled {
            let shade = min(1, max(0, 0.18 + 0.82 * tri.facing))
            let glow = min(1.12, max(0.78, 0.9 + 0.2 * (tri.depth / 4.5)))
            if tri.spike && tri.facing > 0.72 {
                NSColor(srgbRed: min(1, (deepOrange.r + (hotOrange.r - deepOrange.r) * shade) * glow),
                        green: min(1, (deepOrange.g + (hotOrange.g - deepOrange.g) * shade) * glow),
                        blue: min(1, (deepOrange.b + (hotOrange.b - deepOrange.b) * shade) * glow), alpha: 1).setFill()
            } else if tri.spike {
                NSColor(srgbRed: (dark.r + (steel.r - dark.r) * shade) * glow,
                        green: (dark.g + (steel.g - dark.g) * shade) * glow,
                        blue: (dark.b + (steel.b - dark.b) * shade) * glow, alpha: 1).setFill()
            } else {
                NSColor(srgbRed: dark.r * (0.55 + 0.45 * shade), green: dark.g * (0.55 + 0.45 * shade),
                        blue: dark.b * (0.55 + 0.45 * shade), alpha: 1).setFill()
            }
        } else {
            NSColor.black.setFill()
        }
        path.fill()
        if filled {
            NSColor.black.withAlphaComponent(0.32).setStroke()
            path.lineWidth = 1.1
            path.stroke()
        }
    }
}

let directory = URL(fileURLWithPath: CommandLine.arguments[1])
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = points * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                      colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        let ctx = NSGraphicsContext.current!.cgContext
        ctx.scaleBy(x: CGFloat(pixels) / 100, y: CGFloat(pixels) / 100)
        let plate = NSBezierPath(roundedRect: NSRect(x: 8, y: 8, width: 84, height: 84), xRadius: 20, yRadius: 20)
        let darkPlate = NSColor(srgbRed: 0.07, green: 0.08, blue: 0.09, alpha: 1)
        let gunmetal = NSColor(srgbRed: 0.16, green: 0.19, blue: 0.22, alpha: 1)
        NSGradient(starting: darkPlate, ending: gunmetal)!.draw(in: plate, angle: 65)
        NSColor.white.withAlphaComponent(0.14).setStroke()
        plate.lineWidth = 1.5
        plate.stroke()
        polyhedron(in: ctx, filled: true)
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 1 ? "" : "@2x"
        let name = "icon_\(points)x\(points)\(suffix).png"
        try bitmap.representation(using: .png, properties: [:])!.write(to: directory.appendingPathComponent(name))
    }
}

// Menu-bar icon: full-color 3D render on transparency (not a flat template). 18pt at 2x and 3x.
for (scale, suffix) in [(2, "@2x"), (3, "@3x")] {
    let pixels = 18 * scale
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                  bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                  colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
    let ctx = NSGraphicsContext.current!.cgContext
    ctx.scaleBy(x: CGFloat(pixels) / 100, y: CGFloat(pixels) / 100)
    polyhedron(in: ctx, filled: true)
    NSGraphicsContext.restoreGraphicsState()
    try bitmap.representation(using: .png, properties: [:])!.write(to: directory.appendingPathComponent("MenuIcon\(suffix).png"))
}
