Route modules of the fixture server: one file per console area, each a default-exported `RouteModule`
(`server.ts`) that answers the requests of its area and returns `true`, or returns `false`. The server loads
every `.ts` file here in name order. Records come from the typed world builders in `../worlds/` and `../world.ts`.
