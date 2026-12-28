// Run inside the Mongo container. Read credentials from its existing environment.
const admin = db.getSiblingDB('admin');
admin.auth(process.env.MONGO_INITDB_ROOT_USERNAME, process.env.MONGO_INITDB_ROOT_PASSWORD);
// All demo cases requiring a person, in PostgreSQL visit order.
const demo = db.getSiblingDB('shramii_demo');
printjson(demo.decision_logs.find(
    { human_handoff: true },
    { _id: 0, visit_id: 1, source: 1, reason: 1, human_handoff: 1 }
).sort({ visit_id: 1 }).toArray());
