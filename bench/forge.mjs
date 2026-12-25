// Use the packaged server directly. Avoid starting a persistent dashboard daemon.
import {createServer} from "./node_modules/forge-terminal-mcp/dist/server.js";
import {StdioServerTransport} from "./node_modules/forge-terminal-mcp/dist/chunk-1dpyp17c.js";
const {server,manager}=createServer({maxSessions:10,idleTimeout:1800000,
  bufferSize:1048576,shell:"/bin/bash",dashboard:false,exitedTtl:3600000});
await manager.init();
await server.connect(new StdioServerTransport());
process.stdin.on("end",()=>process.exit(0));
