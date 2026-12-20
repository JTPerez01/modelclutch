import AppKit

// Industrial clutch gear: gunmetal plate, steel toothed ring, safety-orange hex hub.
// The same geometry renders the monochrome menu-bar template icon. One 100-unit grid.
let directory = URL(fileURLWithPath: CommandLine.arguments[1])

func gear(in ctx: CGContext, tooth: NSColor, ring: NSColor, hub: NSColor, bore: NSColor?) {
    tooth.setFill()
    for i in 0..<12 {
        NSGraphicsContext.saveGraphicsState()
        ctx.translateBy(x: 50, y: 50)
        ctx.rotate(by: CGFloat(i) * .pi / 6)
        NSBezierPath(roundedRect: NSRect(x: -5.5, y: 22, width: 11, height: 16), xRadius: 5, yRadius: 5).fill()
        NSGraphicsContext.restoreGraphicsState()
    }
    let ringPath = NSBezierPath(ovalIn: NSRect(x: 27, y: 27, width: 46, height: 46))
    ringPath.lineWidth = 10
    ring.setStroke()
    ringPath.stroke()
    let hex = NSBezierPath()
    for i in 0..<6 {
        let a = CGFloat(i) * .pi / 3
        let p = NSPoint(x: 50 + 12 * cos(a), y: 50 + 12 * sin(a))
        if i == 0 { hex.move(to: p) } else { hex.line(to: p) }
    }
    hex.close()
    hub.setFill()
    hex.fill()
    if let bore {
        bore.setFill()
        NSBezierPath(ovalIn: NSRect(x: 46, y: 46, width: 8, height: 8)).fill()
    }
}

let steel = NSColor(srgbRed: 0.85, green: 0.88, blue: 0.91, alpha: 1)
let orange = NSColor(srgbRed: 1, green: 0.48, blue: 0.10, alpha: 1)
let bore = NSColor(srgbRed: 0.05, green: 0.05, blue: 0.06, alpha: 1)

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
        let dark = NSColor(srgbRed: 0.07, green: 0.08, blue: 0.09, alpha: 1)
        let gunmetal = NSColor(srgbRed: 0.16, green: 0.19, blue: 0.22, alpha: 1)
        NSGradient(starting: dark, ending: gunmetal)!.draw(in: plate, angle: 65)
        NSColor.white.withAlphaComponent(0.14).setStroke()
        plate.lineWidth = 1.5
        plate.stroke()
        gear(in: ctx, tooth: steel, ring: steel, hub: orange, bore: bore)
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 1 ? "" : "@2x"
        let name = "icon_\(points)x\(points)\(suffix).png"
        try bitmap.representation(using: .png, properties: [:])!.write(to: directory.appendingPathComponent(name))
    }
}

// Menu-bar template: solid black shapes, transparent bore. 18pt at 2x and 3x.
for (scale, suffix) in [(2, "@2x"), (3, "@3x")] {
    let pixels = 18 * scale
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                  bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                  colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
    let ctx = NSGraphicsContext.current!.cgContext
    ctx.scaleBy(x: CGFloat(pixels) / 100, y: CGFloat(pixels) / 100)
    let black = NSColor.black
    gear(in: ctx, tooth: black, ring: black, hub: black, bore: nil)
    NSGraphicsContext.restoreGraphicsState()
    try bitmap.representation(using: .png, properties: [:])!.write(to: directory.appendingPathComponent("MenuIcon\(suffix).png"))
}
