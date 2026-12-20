import AppKit

// Great stellated dodecahedron (Kepler, Harmonices Mundi, 1619): the twelve faces of a
// dodecahedron extended into pentagrams, drawn as intersecting star faces back-to-front
// along a five-fold axis. The same projection renders the monochrome menu-bar template.
typealias V = (x: Double, y: Double, z: Double)
func sub(_ a: V, _ b: V) -> V { (a.x - b.x, a.y - b.y, a.z - b.z) }
func dot(_ a: V, _ b: V) -> Double { a.x * b.x + a.y * b.y + a.z * b.z }
func cross(_ a: V, _ b: V) -> V { (a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x) }
func len(_ a: V) -> Double { sqrt(dot(a, a)) }
func norm(_ a: V) -> V { let l = len(a); return (a.x / l, a.y / l, a.z / l) }

let phi = (1 + sqrt(5)) / 2
// Regular dodecahedron vertices.
var dodeca: [V] = []
for sx in [-1.0, 1.0] { for sy in [-1.0, 1.0] { for sz in [-1.0, 1.0] { dodeca.append((sx, sy, sz)) } } }
for a in [-1.0, 1.0] { for b in [-1.0, 1.0] {
    dodeca.append((0, a * phi, b / phi))
    dodeca.append((a / phi, 0, b * phi))
    dodeca.append((a * phi, b / phi, 0))
} }
// Face normals point along icosahedron vertices; use one as the view direction (five-fold axis).
let viewDir = norm((0, 1, phi))
var faceNormals: [V] = []
for a in [-1.0, 1.0] { for b in [-1.0, 1.0] {
    faceNormals.append(norm((0, a, b * phi)))
    faceNormals.append(norm((a, b * phi, 0)))
    faceNormals.append(norm((a * phi, 0, b)))
} }
let uAxis = norm(cross((1, 0, 0), viewDir))
let vAxis = cross(viewDir, uAxis)
let spin = 0.32
let cs = cos(spin), sn = sin(spin)
func proj(_ p: V) -> (x: Double, y: Double, z: Double) {
    let x = dot(p, uAxis), y = dot(p, vAxis)
    return (x * cs - y * sn, x * sn + y * cs, dot(p, viewDir))
}

struct StarFace { let tips: [V]; let depth: Double; let facing: Double }
var starFaces: [StarFace] = []
var maxRadius = 0.0
for n in faceNormals {
    let scores = dodeca.map { dot($0, n) }
    let top = scores.max()!
    let verts = dodeca.enumerated().filter { abs(scores[$0.offset] - top) < 1e-9 }.map { $0.element }
    guard verts.count == 5 else { continue }
    let c: V = (verts.reduce(0.0) { $0 + $1.x } / 5, verts.reduce(0.0) { $0 + $1.y } / 5, verts.reduce(0.0) { $0 + $1.z } / 5)
    let t1 = norm(cross(n, (1, 0, 0)))
    let t2 = cross(n, t1)
    let ordered = verts.sorted {
        atan2(dot(sub($0, c), t2), dot(sub($0, c), t1)) < atan2(dot(sub($1, c), t2), dot(sub($1, c), t1))
    }
    // Extend each face into its pentagram: tips pushed past the pentagon vertices.
    let tips = ordered.map { v -> V in
        (c.x + (v.x - c.x) * 1.58, c.y + (v.y - c.y) * 1.58, c.z + (v.z - c.z) * 1.58)
    }
    for tip in tips { maxRadius = max(maxRadius, sqrt(dot(proj(tip), proj(tip)) - proj(tip).z * proj(tip).z)) }
    let light = norm((viewDir.x + 0.4 * uAxis.x + 0.25 * vAxis.x,
                      viewDir.y + 0.4 * uAxis.y + 0.25 * vAxis.y,
                      viewDir.z + 0.4 * uAxis.z + 0.25 * vAxis.z))
    starFaces.append(StarFace(tips: tips, depth: dot(c, viewDir), facing: dot(n, light)))
}
starFaces.sort { $0.depth < $1.depth }
let frontFace = starFaces.map(\.depth).max()!

func point(_ p: V) -> NSPoint {
    let q = proj(p), s = 36 / maxRadius
    return NSPoint(x: 50 + q.x * s, y: 50 + q.y * s)
}

func polyhedron(in ctx: CGContext, filled: Bool) {
    let dark = (r: 0.14, g: 0.17, b: 0.20), steel = (r: 0.86, g: 0.89, b: 0.92)
    let deepOrange = (r: 0.82, g: 0.33, b: 0.04), hotOrange = (r: 1.0, g: 0.56, b: 0.16)
    let starOrder = [0, 2, 4, 1, 3]
    for face in starFaces {
        let path = NSBezierPath()
        for (i, idx) in starOrder.enumerated() {
            if i == 0 { path.move(to: point(face.tips[idx])) } else { path.line(to: point(face.tips[idx])) }
        }
        path.close()
        if filled {
            let t = min(1, max(0, 0.12 + 0.88 * face.facing))
            if face.depth == frontFace {
                NSColor(srgbRed: deepOrange.r + (hotOrange.r - deepOrange.r) * t,
                        green: deepOrange.g + (hotOrange.g - deepOrange.g) * t,
                        blue: deepOrange.b + (hotOrange.b - deepOrange.b) * t, alpha: 1).setFill()
            } else {
                NSColor(srgbRed: dark.r + (steel.r - dark.r) * t,
                        green: dark.g + (steel.g - dark.g) * t,
                        blue: dark.b + (steel.b - dark.b) * t, alpha: 1).setFill()
            }
        } else {
            NSColor.black.setFill()
        }
        path.fill()
        if filled {
            NSColor.white.withAlphaComponent(0.55).setStroke()
            path.lineWidth = 1.4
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

// Menu-bar template: solid silhouette of the stellated star. 18pt at 2x and 3x.
for (scale, suffix) in [(2, "@2x"), (3, "@3x")] {
    let pixels = 18 * scale
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                  bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                  colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
    let ctx = NSGraphicsContext.current!.cgContext
    ctx.scaleBy(x: CGFloat(pixels) / 100, y: CGFloat(pixels) / 100)
    polyhedron(in: ctx, filled: false)
    NSGraphicsContext.restoreGraphicsState()
    try bitmap.representation(using: .png, properties: [:])!.write(to: directory.appendingPathComponent("MenuIcon\(suffix).png"))
}
