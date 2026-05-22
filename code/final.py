import os
import json
import time
import datetime
from neo4j import GraphDatabase
from collections import defaultdict
from dotenv import load_dotenv

load_dotenv()

class TransportApp:
    def __init__(self, uri, auth):
        self.driver = GraphDatabase.driver(uri, auth=auth)

    def close(self):
        self.driver.close()
        
    def delete_gds_graph(self) :
        self.delete_gds_graph1()
        self.delete_gds_graph2()
        self.delete_gds_graph3()
        
    def delete_gds_graph1(self):
        print("기존 가상 메모리 그래프(network_best) 삭제 요청...")
        with self.driver.session(database="neo4j") as session:
            drop_query = "CALL gds.graph.drop('network_best', false) YIELD graphName;"
            try:
                session.run(drop_query)
                time.sleep(0.5) 
            except Exception:
                pass
            
    # network_subway_best
    def delete_gds_graph2(self):
        print("기존 가상 메모리 그래프(network_subway_best) 삭제 요청...")
        with self.driver.session(database="neo4j") as session:
            drop_query = "CALL gds.graph.drop('network_subway_best', false) YIELD graphName;"
            try:
                session.run(drop_query)
                time.sleep(0.5) 
            except Exception:
                pass
    
    def delete_gds_graph3(self):
        print("기존 가상 메모리 그래프(network_bus_only) 삭제 요청...")
        with self.driver.session(database="neo4j") as session:
            drop_query = "CALL gds.graph.drop('network_bus_only', false) YIELD graphName;"
            try:
                session.run(drop_query)
                time.sleep(0.3) 
            except Exception:
                pass
            
    def build_gds_graph1(self) :
        print("Best GDS Graph [수단 탑승 최우선 및 도보 차선책 계층화형] 가상 프로젝션 빌드 시작...")
        with self.driver.session(database="neo4j") as session:
            project_query = """
            CALL gds.graph.project.cypher(
                'network_best',
                'MATCH (s:Station) RETURN id(s) AS id',
                
                'MATCH (s1:Station)-[r:NEXT_STOP|ALIGHT]->(s2:Station)
                RETURN id(s1) AS source, id(s2) AS target, type(r) AS type, 
                        (toFloat(coalesce(r.duration_normal, 120)) / 60.0) AS weight
                
                UNION ALL
                
                MATCH (s1:Station)-[b:BOARD]->(s2:Station)
                RETURN id(s1) AS source, id(s2) AS target, "BOARD" AS type, 
                        (toFloat(coalesce(b.duration_normal, 180)) / 60.0) + 2.0 AS weight
                
                UNION ALL
                
                // 🏃‍♂️ [도보 가중치 패널티 스케일링 현실화]
                MATCH (s1:Station)-[tf:TRANSFER]->(s2:Station)
                WHERE tf.type = "TRANSFER"
                WITH s1, s2, tf, (toFloat(coalesce(tf.duration_normal, 0))) AS dur_sec
                RETURN id(s1) AS source, id(s2) AS target, "TRANSFER" AS type, 
                        CASE 
                        // 도보 거리가 너무 길어질 경우 (3분 초과) 패널티를 크게 주어 장거리 도보 차단
                        WHEN dur_sec > 180 THEN 
                            15.0 + ((180 / 60.0) * 1.5) + (((dur_sec - 180) / 60.0) * 10.0)
                        // [수정] 단거리 도보(300m 이내)는 고정 패널티를 5분으로 대폭 축소!
                        // 이로 인해 불필요하게 버스를 한 번 더 갈아타는 무의미한 환승 루프를 방지합니다.
                        ELSE 
                            5.0 + (dur_sec / 60.0) * 1.2
                        END AS weight'
            )
            """
            try:
                project_result = session.run(project_query)
                record = project_result.single()
                if record:
                    print("🎉 [성공] 수단 탑승 우선순위 계층화 가상 그래프 빌드 완료!")
            except Exception as e:
                print(f"\n❌ 가상 그래프 빌드 함수 내부 에러: {e}\n")
                raise e
    
    def build_gds_graph2(self):
        print("Subway GDS Graph [데이터 속성 맞춤 지하철 최우선형] 가상 프로젝션 빌드 시작...")
        with self.driver.session(database="neo4j") as session:
            # 1. 안전장치: 기존 그래프가 혹시라도 꼬여있다면 강제 드랍
            try:
                session.run("CALL gds.graph.drop('network_subway_best', false)")
                time.sleep(0.2)
            except Exception:
                pass

            # 2. 프로젝션 쿼리 빌드 (모든 유동적 속성에 coalesce 방어막 장착)
            project_query = """
            CALL gds.graph.project.cypher(
                'network_subway_best',
                'MATCH (s:Station) RETURN id(s) AS id',
                
                // [A] 주행 및 하차 구간 (NEXT_STOP, ALIGHT)
                'MATCH (s1:Station)-[r:NEXT_STOP|ALIGHT]->(s2:Station)
                WITH s1, s2, r, (toFloat(coalesce(r.duration_normal, 120)) / 60.0) AS base_weight
                RETURN id(s1) AS source, id(s2) AS target, type(r) AS type,
                       CASE 
                         WHEN coalesce(r.type, "") = "SUBWAY" OR coalesce(s1.type, "") = "SUBWAY" OR coalesce(s2.type, "") = "SUBWAY" THEN base_weight * 0.25
                         ELSE base_weight 
                       END AS weight
                
                UNION ALL
                
                // [B] 탑승 구간 (BOARD)
                MATCH (s1:Station)-[b:BOARD]->(s2:Station)
                WITH s1, s2, b, (toFloat(coalesce(b.duration_normal, 180)) / 60.0) AS board_cost
                RETURN id(s1) AS source, id(s2) AS target, "BOARD" AS type,
                       CASE 
                         WHEN coalesce(s2.type, "") = "SUBWAY" THEN board_cost * 0.1
                         ELSE board_cost + 12.0
                       END AS weight
                
                UNION ALL
                
                // [C] 🏃‍♂️ 환승 및 도보 구간 (TRANSFER)
                MATCH (s1:Station)-[tf:TRANSFER]->(s2:Station)
                WHERE coalesce(tf.type, "") = "TRANSFER"
                WITH s1, s2, tf, (toFloat(coalesce(tf.duration_normal, 0))) AS dur_sec
                RETURN id(s1) AS source, id(s2) AS target, "TRANSFER" AS type, 
                       CASE 
                         WHEN dur_sec > 180 THEN 
                             35.0 + (((dur_sec - 180) / 60.0) * 15.0)
                         ELSE 
                             2.0 + (dur_sec / 60.0) * 1.1
                       END AS weight'
            )
            """
            try:
                project_result = session.run(project_query)
                record = project_result.single()
                if record and record["graphName"]:
                    print(f"🎉 [성공] 가상 그래프 '{record['graphName']}' 메모리 프로젝션 빌드 성공!")
                    print(f"   - 노드 수: {record['nodeCount']}, 간선 수: {record['relationshipCount']}")
            except Exception as e:
                print(f"\n❌ [치명적 오류] 가상 그래프 빌드 함수 내부에서 프로젝션 실패: {e}\n")
                raise e
    
    def build_gds_graph3(self):
        print("Bus-Only GDS Graph [OOM 방어형 초경량 레이어 격리] 빌드 시작...")
        with self.driver.session(database="neo4j") as session:
            try:
                session.run("CALL gds.graph.drop('network_bus_only', false)")
                time.sleep(0.2)
            except Exception:
                pass

            # 💡 [OOM 박멸 핵심]: WHERE 조건의 문자열 연산을 전면 제거하고 
            #    라벨과 관계선 종류 자체를 분리하여 오직 'BUS' 관련 컴포넌트만 메모리에 다이렉트로 올립니다.
            project_query = """
            CALL gds.graph.project.cypher(
                'network_bus_only',
                
                // 1. 노드 로더 (지하철역 코드를 사전에 배제한 버스 정류소 노드만 타겟팅)
                'MATCH (s:Station) 
                 WHERE NOT s.node_id STARTS WITH "SUBWAY" AND NOT s.node_id CONTAINS "_호선"
                 RETURN id(s) AS id',
                
                // 2. 간선 로더 (복잡한 CASE WHEN 구문을 완전 배제하여 Java Heap 부하 최소화)
                'MATCH (s1:Station)-[r:NEXT_STOP|ALIGHT]->(s2:Station)
                 WHERE NOT s1.node_id STARTS WITH "SUBWAY" AND NOT s2.node_id STARTS WITH "SUBWAY"
                 RETURN id(s1) AS source, id(s2) AS target, type(r) AS type, (toFloat(coalesce(r.duration_normal, 120)) / 60.0) AS weight
                
                 UNION ALL
                
                 MATCH (s1:Station)-[b:BOARD]->(s2:Station)
                 WHERE NOT s1.node_id STARTS WITH "SUBWAY" AND NOT s2.node_id STARTS WITH "SUBWAY"
                 RETURN id(s1) AS source, id(s2) AS target, "BOARD" AS type, (toFloat(coalesce(b.duration_normal, 180)) / 60.0) + 2.0 AS weight
                
                 UNION ALL
                
                 // 도보 환승선 로딩 (지하철 환승통로 sub_type 원천 필터링 및 연산 제거)
                 MATCH (s1:Station)-[tf:TRANSFER]->(s2:Station)
                 WHERE (NOT s1.node_id STARTS WITH "SUBWAY") AND (NOT s2.node_id STARTS WITH "SUBWAY") 
                   AND (coalesce(tf.sub_type, "") <> "SUBWAY_TRANSFER")
                 RETURN id(s1) AS source, id(s2) AS target, "TRANSFER" AS type, (toFloat(coalesce(tf.duration_normal, 0)) / 60.0) AS weight'
            )
            """
            try:
                project_result = session.run(project_query)
                record = project_result.single()
                if record and record["graphName"]:
                    print(f"🎉 [성공] 가상 그래프 '{record['graphName']}' OOM 우회 빌드 성공!")
                    print(f"   - 버스 레이어 노드 수: {record['nodeCount']}, 간선 수: {record['relationshipCount']}")
            except Exception as e:
                print(f"\n❌ [빌드 실패] 여전히 메모리가 부족합니다. 설정을 변경하거나 재부팅이 필요할 수 있습니다: {e}\n")
                raise e
            
    
            
    def get_optimal_path1(self, start_id, end_id, current_time=None, blocked_ids=[]):
        if not current_time:
            now = datetime.datetime.now()
            hour = now.hour
            minute = now.minute
            if 0 <= hour <= 3: hour += 24
            current_time = f"{str(hour).zfill(2)}:{str(minute).zfill(2)}"
        if not blocked_ids: blocked_ids = []
        
        # ⭐️ 버스와 지하철의 ID 체계 차이로 인한 레코드 증발 버그를 완벽히 튜닝한 최종 쿼리
        cypher_query = """
        // 1. 출발 마스터 노드와 목적지 마스터 노드를 정확히 타겟팅
        MATCH (start:Station {node_id: $start_id, is_master: true})  
        MATCH (end:Station {node_id: $end_id, is_master: true})    

        // 2. 관문 독점 캡슐화 (종점 우회 꼼수 방지)
        WITH start, end, end AS end_gateway

        // 3. 다중 타겟 다익스트라 고속 스트림 가동
        WITH start, end, collect(DISTINCT end_gateway) AS targetNodes
        CALL gds.shortestPath.dijkstra.stream('network_best', {
            sourceNode: start,
            targetNodes: targetNodes,
            relationshipWeightProperty: 'weight'
        })
        YIELD index, nodeIds, totalCost
        
        

        // 4. 경로 노드 리스트 복원
        WITH index AS raw_idx, [nodeId IN nodeIds | gds.util.asNode(nodeId)] AS finalNodes, totalCost

        // 5. 첫 단추가 BOARD(탑승) 관계선으로 시작하는지 검증
        WHERE finalNodes[1].is_master = false

        // 6. 독립적 대안 경로 필터링 (중복율 80% 기준)
        WITH finalNodes, totalCost, [i IN range(0, size(finalNodes)-2) | finalNodes[i].node_id + "->" + finalNodes[i+1].node_id] AS pathLinks
        WITH collect({nodes: finalNodes, links: pathLinks, cost: totalCost}) AS raw_all_paths
        WITH reduce(acc = {accepted: [], all_links: []}, p IN raw_all_paths |
            CASE 
              WHEN size(acc.accepted) = 0 THEN {accepted: acc.accepted + p, all_links: acc.all_links + p.links}
              WHEN toFloat(size([lk IN p.links WHERE lk IN acc.all_links])) / size(p.links) <= 0.5 THEN {accepted: acc.accepted + p, all_links: acc.all_links + p.links}
              ELSE acc 
            END
        ) AS filter_result

        // 7. 필터링을 통과한 독립 대안 경로들만 전개
        UNWIND range(0, size(filter_result.accepted)-1) AS path_idx
        WITH path_idx, filter_result.accepted[path_idx].nodes AS finalNodes, filter_result.accepted[path_idx].cost AS totalCost

        // 8. 정류장 구간 순번(idx)별 평탄화 전개
        UNWIND range(0, size(finalNodes)-2) AS idx
        WITH path_idx, totalCost, idx, finalNodes[idx] AS fs1, finalNodes[idx+1] AS fs2

        // 9. 멀티레이어 세부 간선 정보 고속 매칭
        OPTIONAL MATCH (fs1)-[ns:NEXT_STOP]->(fs2)
        OPTIONAL MATCH (r_node:Route {route_id: ns.route_id})
        WHERE coalesce(r_node.starttime, '00:00') <= $current_time 
          AND $current_time <= coalesce(r_node.endtime, '26:00')

        OPTIONAL MATCH (fs1)-[b:BOARD]->(fs2)
        OPTIONAL MATCH (p_r:Route {route_id: fs2.route_id}) 

        OPTIONAL MATCH (fs1)-[a:ALIGHT]->(fs2)
        OPTIONAL MATCH (fs1)-[tf_rel:TRANSFER]->(fs2)

        WITH path_idx, totalCost, idx, fs1, fs2, ns, r_node, b, p_r, a, tf_rel,
             CASE 
               WHEN ns IS NOT NULL THEN 'NEXT_STOP'
               WHEN b  IS NOT NULL THEN 'BOARD'
               WHEN a  IS NOT NULL THEN 'ALIGHT'
               WHEN tf_rel IS NOT NULL THEN 'TRANSFER'
               ELSE null 
             END AS rel_type
             
        // 10. ⭐️ [버그 완벽 박멸]: r_node가 데이터 누락/시간 미매칭으로 null이어도 ns.route_id에서 버스 번호를 추출하는 방어막 장착
        CALL {
            WITH rel_type, fs1, fs2, r_node, ns
            
            WITH rel_type, fs1, fs2, r_node, ns,
                 CASE WHEN rel_type = 'NEXT_STOP' AND NOT fs1.node_id STARTS WITH 'SUBWAY' AND fs1.node_id CONTAINS '_' 
                      THEN split(fs1.node_id, '_')[0] ELSE null END AS m1_id,
                 CASE WHEN rel_type = 'NEXT_STOP' AND NOT fs2.node_id STARTS WITH 'SUBWAY' AND fs2.node_id CONTAINS '_' 
                      THEN split(fs2.node_id, '_')[0] ELSE null END AS m2_id
            
            // 물리 버스 마스터 노드 기반 주변 공유 버스 수집
            OPTIONAL MATCH (m1:Station {node_id: m1_id, is_master: true})
            OPTIONAL MATCH (m2:Station {node_id: m2_id, is_master: true})
            
            OPTIONAL MATCH (m1)-[:BOARD]->(p1:Station)-[all_ns:NEXT_STOP]->(p2:Station)-[:ALIGHT]->(m2)
            OPTIONAL MATCH (all_r:Route {route_id: all_ns.route_id})
            
            WITH rel_type, fs1, fs2, r_node, ns,
                 collect(DISTINCT coalesce(all_r.num, all_r.name)) AS all_sharing_routes
                 
            // r_node가 유실되어도 ns.route_id(예: "8551" 또는 "120000_8551"의 버스 뒷번호 부분)에서 백업 명칭 강제 추출
            WITH rel_type, fs1, fs2, r_node, ns, all_sharing_routes,
                 coalesce(r_node.num, r_node.name, 
                          CASE WHEN ns.route_id CONTAINS '_' THEN split(ns.route_id, '_')[1] ELSE ns.route_id END
                 ) AS backup_route_name
                 
            WITH rel_type, fs1, fs2, backup_route_name,
                 CASE 
                   WHEN rel_type = 'NEXT_STOP' THEN 
                     CASE 
                       WHEN size(all_sharing_routes) > 0 THEN apoc.coll.toSet(all_sharing_routes + backup_route_name)
                       ELSE [backup_route_name]
                     END
                   ELSE [] 
                 END AS final_routes
            RETURN final_routes
        }

        // 11. 딕셔너리 생성 및 정렬
        WITH path_idx, totalCost, idx, {
          idx: idx,
          from_id: fs1.node_id, 
          from_name: fs1.name,       
          to_id: fs2.node_id, 
          to_name: fs2.name,         
          rel_type: rel_type,
          route_name: CASE 
                        WHEN rel_type = 'TRANSFER' THEN '도보' 
                        WHEN rel_type = 'BOARD' THEN coalesce(p_r.num, p_r.name) + ' 대기'
                        WHEN rel_type = 'ALIGHT' THEN '하차'
                        ELSE apoc.text.join(final_routes, ',')
                      END,
          distance: coalesce(coalesce(ns, b, a, tf_rel).distance, 0),
          duration_sec: coalesce(coalesce(ns, b, a, tf_rel).duration_normal, 0)
        } AS record
        ORDER BY totalCost ASC, idx ASC

        // 12. 최종 패킹 반환
        RETURN 
          path_idx,
          totalCost, 
          collect(record) AS path_records
        ORDER BY totalCost ASC
        """
        
        try:
            with self.driver.session(database="neo4j") as session:
                result = session.run(
                    cypher_query, 
                    start_id=start_id, 
                    end_id=end_id, 
                    current_time=current_time
                )
                return [dict(record) for record in result]
        except Exception as e:
            print(f"❌ Neo4j 쿼리 실행 중 에러 발생: {e}")
            return []
        
    def get_optimal_path2(self, start_id, end_id, current_time=None, blocked_ids=[]):
        cypher_query = """
        MATCH (start:Station {node_id: $start_id, is_master: true})  
        MATCH (end:Station {node_id: $end_id, is_master: true})    
        WITH start, end
        CALL gds.shortestPath.yens.stream('network_subway_best', {
            sourceNode: id(start), targetNode: id(end), k: 15, relationshipWeightProperty: 'weight'
        })
        YIELD index, nodeIds, totalCost

        WITH index AS raw_idx, [nodeId IN nodeIds | gds.util.asNode(nodeId)] AS finalNodes, totalCost
        WHERE NONE(node IN finalNodes WHERE node.node_id IN $blocked_ids)
        WITH finalNodes, totalCost

        WITH finalNodes, totalCost, [i IN range(0, size(finalNodes)-2) | finalNodes[i].node_id + "->" + finalNodes[i+1].node_id] AS pathLinks
        WITH collect({nodes: finalNodes, links: pathLinks, cost: totalCost}) AS raw_all_paths
        
        WITH reduce(acc = {accepted: [], all_links: []}, p IN raw_all_paths |
            CASE 
              WHEN size(acc.accepted) < 3 THEN {accepted: acc.accepted + p, all_links: acc.all_links + p.links}
              WHEN toFloat(size([lk IN p.links WHERE lk IN acc.all_links])) / size(p.links) <= 0.85 THEN {accepted: acc.accepted + p, all_links: acc.all_links + p.links}
              ELSE acc 
            END
        ) AS filter_result

        UNWIND range(0, size(filter_result.accepted)-1) AS path_idx
        WITH path_idx, filter_result.accepted[path_idx].nodes AS finalNodes, filter_result.accepted[path_idx].cost AS totalCost

        UNWIND range(0, size(finalNodes)-2) AS idx
        WITH path_idx, totalCost, idx, finalNodes[idx] AS fs1, finalNodes[idx+1] AS fs2

        OPTIONAL MATCH (fs1)-[ns:NEXT_STOP]->(fs2)
        OPTIONAL MATCH (r_node:Route {route_id: ns.route_id})

        OPTIONAL MATCH (fs1)-[b:BOARD]->(fs2)
        OPTIONAL MATCH (p_r:Route {route_id: fs2.route_id}) 
        OPTIONAL MATCH (fs1)-[a:ALIGHT]->(fs2)
        OPTIONAL MATCH (fs1)-[tf_rel:TRANSFER]->(fs2)

        WITH path_idx, totalCost, idx, fs1, fs2, ns, r_node, b, p_r, a, tf_rel,
             CASE 
               WHEN ns IS NOT NULL THEN 'NEXT_STOP'
               WHEN b  IS NOT NULL THEN 'BOARD'
               WHEN a  IS NOT NULL THEN 'ALIGHT'
               WHEN tf_rel IS NOT NULL THEN 'TRANSFER'
               ELSE null 
             END AS rel_type
             
        CALL {
            WITH rel_type, fs1, fs2, r_node, ns
            WITH rel_type, fs1, fs2, r_node, ns,
                 CASE WHEN rel_type = 'NEXT_STOP' AND coalesce(fs1.type, '') <> "SUBWAY" AND fs1.node_id CONTAINS '_' THEN split(fs1.node_id, '_')[0] ELSE null END AS m1_id,
                 CASE WHEN rel_type = 'NEXT_STOP' AND coalesce(fs2.type, '') <> "SUBWAY" AND fs2.node_id CONTAINS '_' THEN split(fs2.node_id, '_')[0] ELSE null END AS m2_id
            
            OPTIONAL MATCH (m1:Station {node_id: m1_id, is_master: true})
            OPTIONAL MATCH (m2:Station {node_id: m2_id, is_master: true})
            OPTIONAL MATCH (m1)-[:BOARD]->(p1:Station)-[all_ns:NEXT_STOP]->(p2:Station)-[:ALIGHT]->(m2)
            OPTIONAL MATCH (all_r:Route {route_id: all_ns.route_id})
            
            WITH rel_type, fs1, fs2, r_node, ns, collect(DISTINCT coalesce(all_r.num, all_r.name)) AS all_sharing_routes
            WITH rel_type, fs1, fs2, r_node, ns, all_sharing_routes,
                 coalesce(r_node.num, r_node.name, CASE WHEN ns.route_id CONTAINS '_' THEN split(ns.route_id, '_')[1] ELSE ns.route_id END) AS backup_route_name
                 
            WITH rel_type, fs1, fs2, backup_route_name,
                 CASE 
                   WHEN rel_type = 'NEXT_STOP' THEN 
                     CASE 
                       WHEN size(all_sharing_routes) > 0 THEN apoc.coll.toSet(all_sharing_routes + backup_route_name)
                       ELSE [backup_route_name]
                     END
                   ELSE [] 
                 END AS final_routes
            RETURN final_routes
        }

        WITH path_idx, totalCost, idx, fs1, fs2, rel_type, ns, r_node, b, p_r, a, tf_rel, final_routes
        WHERE rel_type IS NOT NULL

        WITH path_idx, totalCost, idx, {
          idx: idx, from_id: fs1.node_id, from_name: fs1.name, to_id: fs2.node_id, to_name: fs2.name, rel_type: rel_type,
          route_name: CASE 
                        WHEN rel_type = 'TRANSFER' THEN '도보' 
                        WHEN rel_type = 'BOARD' THEN coalesce(p_r.num, p_r.name) + ' 대기'
                        WHEN rel_type = 'ALIGHT' THEN '하차'
                        ELSE apoc.text.join(final_routes, ',')
                      END,
          distance: coalesce(coalesce(ns, b, a, tf_rel).distance, 0),
          duration_sec: coalesce(coalesce(ns, b, a, tf_rel).duration_normal, 0)
        } AS record
        ORDER BY totalCost ASC, idx ASC

        RETURN path_idx, totalCost, collect(record) AS path_records
        ORDER BY totalCost ASC
        """
        try:
            with self.driver.session(database="neo4j") as session:
                result = session.run(cypher_query, start_id=start_id, end_id=end_id, blocked_ids=blocked_ids)
                return [dict(record) for record in result]
        except Exception as e:
            return []
        
    def get_optimal_path3(self, start_id, end_id, current_time=None, blocked_ids=[]):
        if not current_time:
            now = datetime.datetime.now()
            hour = now.hour
            minute = now.minute
            if 0 <= hour <= 3: hour += 24
            current_time = f"{str(hour).zfill(2)}:{str(minute).zfill(2)}"
        if not blocked_ids: blocked_ids = []

        cypher_query = """
        // 1. 출발 버스 마스터 노드와 목적지 버스 마스터 노드 매칭
        MATCH (start:Station {node_id: $start_id, is_master: true})  
        MATCH (end:Station {node_id: $end_id, is_master: true})    
        WITH id(start) AS srcId, id(end) AS tgtId
        
        // 2. 가상 순수 버스 메모리망에서 대안 경로 탐색
        CALL gds.shortestPath.yens.stream('network_bus_only', {
            sourceNode: srcId, 
            targetNode: tgtId, 
            k: 15, 
            relationshipWeightProperty: 'weight'
        })
        YIELD index, nodeIds, totalCost

        // 3. 우회 차단 및 노드 복원
        WITH index AS raw_idx, [nodeId IN nodeIds | gds.util.asNode(nodeId)] AS finalNodes, totalCost
        WHERE NONE(node IN finalNodes WHERE node.node_id IN $blocked_ids)
        WITH finalNodes, totalCost

        // 4. 경로 중복 필터링
        WITH finalNodes, totalCost, [i IN range(0, size(finalNodes)-2) | finalNodes[i].node_id + "->" + finalNodes[i+1].node_id] AS pathLinks
        WITH collect({nodes: finalNodes, links: pathLinks, cost: totalCost}) AS raw_all_paths
        
        WITH reduce(acc = {accepted: [], all_links: []}, p IN raw_all_paths |
            CASE 
              WHEN size(acc.accepted) = 0 THEN {accepted: acc.accepted + p, all_links: acc.all_links + p.links}
              WHEN toFloat(size([lk IN p.links WHERE lk IN acc.all_links])) / size(p.links) <= 0.80 THEN {accepted: acc.accepted + p, all_links: acc.all_links + p.links}
              ELSE acc 
            END
        ) AS filter_result

        UNWIND range(0, size(filter_result.accepted)-1) AS path_idx
        WITH path_idx, filter_result.accepted[path_idx].nodes AS finalNodes, filter_result.accepted[path_idx].cost AS totalCost

        // 5. 정류장 구간 순번별 데이터 평탄화 전개
        UNWIND range(0, size(finalNodes)-2) AS idx
        WITH path_idx, totalCost, idx, finalNodes[idx] AS fs1, finalNodes[idx+1] AS fs2

        // 6. 관계선 정보 복합 매칭
        OPTIONAL MATCH (fs1)-[ns:NEXT_STOP]->(fs2)
        OPTIONAL MATCH (r_node:Route {route_id: ns.route_id})

        OPTIONAL MATCH (fs1)-[b:BOARD]->(fs2)
        OPTIONAL MATCH (p_r:Route {route_id: fs2.route_id}) 
        OPTIONAL MATCH (fs1)-[a:ALIGHT]->(fs2)
        OPTIONAL MATCH (fs1)-[tf_rel:TRANSFER]->(fs2)

        WITH path_idx, totalCost, idx, fs1, fs2, ns, r_node, b, p_r, a, tf_rel,
             CASE 
               WHEN ns IS NOT NULL THEN 'NEXT_STOP'
               WHEN b  IS NOT NULL THEN 'BOARD'
               WHEN a  IS NOT NULL THEN 'ALIGHT'
               WHEN tf_rel IS NOT NULL THEN 'TRANSFER'
               ELSE null 
             END AS rel_type
             
        // 7. 공유 노선 번호 통합 수집 연산
        CALL {
            WITH rel_type, fs1, fs2, r_node, ns
            WITH rel_type, fs1, fs2, r_node, ns,
                 CASE WHEN rel_type = 'NEXT_STOP' AND fs1.node_id CONTAINS '_' THEN split(fs1.node_id, '_')[0] ELSE null END AS m1_id,
                 CASE WHEN rel_type = 'NEXT_STOP' AND fs2.node_id CONTAINS '_' THEN split(fs2.node_id, '_')[0] ELSE null END AS m2_id
            
            OPTIONAL MATCH (m1:Station {node_id: m1_id, is_master: true})
            OPTIONAL MATCH (m2:Station {node_id: m2_id, is_master: true})
            OPTIONAL MATCH (m1)-[:BOARD]->(p1:Station)-[all_ns:NEXT_STOP]->(p2:Station)-[:ALIGHT]->(m2)
            OPTIONAL MATCH (all_r:Route {route_id: all_ns.route_id})
            
            WITH rel_type, fs1, fs2, r_node, ns, collect(DISTINCT coalesce(all_r.num, all_r.name)) AS all_sharing_routes
            WITH rel_type, fs1, fs2, r_node, ns, all_sharing_routes,
                 coalesce(r_node.num, r_node.name, CASE WHEN ns.route_id CONTAINS '_' THEN split(ns.route_id, '_')[1] ELSE ns.route_id END) AS backup_route_name
                 
            WITH rel_type, fs1, fs2, backup_route_name,
                 CASE 
                   WHEN rel_type = 'NEXT_STOP' THEN 
                     CASE 
                       WHEN size(all_sharing_routes) > 0 THEN apoc.coll.toSet(all_sharing_routes + backup_route_name)
                       ELSE [backup_route_name]
                     END
                   ELSE [] 
                 END AS final_routes
            RETURN final_routes
        }

        WITH path_idx, totalCost, idx, fs1, fs2, rel_type, ns, r_node, b, p_r, a, tf_rel, final_routes
        WHERE rel_type IS NOT NULL

        // 8. 최종 레코드 가공 반환
        WITH path_idx, totalCost, idx, {
          idx: idx, from_id: fs1.node_id, from_name: fs1.name, to_id: fs2.node_id, to_name: fs2.name, rel_type: rel_type,
          route_name: CASE 
                        WHEN rel_type = 'TRANSFER' THEN '도보' 
                        WHEN rel_type = 'BOARD' THEN coalesce(p_r.num, p_r.name) + ' 대기'
                        WHEN rel_type = 'ALIGHT' THEN '하차'
                        ELSE apoc.text.join(final_routes, ',')
                      END,
          distance: coalesce(coalesce(ns, b, a, tf_rel).distance, 0),
          duration_sec: coalesce(coalesce(ns, b, a, tf_rel).duration_normal, 0)
        } AS record
        ORDER BY totalCost ASC, idx ASC

        RETURN path_idx, totalCost, collect(record) AS path_records
        ORDER BY totalCost ASC
        """
        try:
            with self.driver.session(database="neo4j") as session:
                result = session.run(
                    cypher_query, 
                    start_id=start_id, 
                    end_id=end_id, 
                    current_time=current_time, 
                    blocked_ids=blocked_ids
                )
                return [dict(record) for record in result]
        except Exception as e:
            print(f"❌ Query 3 순수 버스망 런타임 에러: {e}")
            return []
    
    def format_perfect_routing_paths(self, records):
        if not records: return []
        
        path_groups = defaultdict(list)
        for path_data in records:
            p_idx = path_data['path_idx']
            for row in path_data['path_records']:
                row['path_idx'] = p_idx
                path_groups[p_idx].append(row)

        results = []
        # 💡 [구조 교정]: 문자열 매칭 대신 정류장 집합(Set)들의 리스트를 보유하여 하위 호환 중복을 무력화합니다.
        existing_path_station_sets = []
        
        def clean_station_core_name(name):
            if not name: return ""
            name = name.split(" (")[0].split("(")[0]
            for i in range(1, 15):
                name = name.replace(f"{i}번출구", "")
            return name.strip().rstrip('.')

        for path_idx, rows in path_groups.items():
            rows.sort(key=lambda x: x['idx'])
            
            compressed_segments = []
            current_seg = None
            active_bus_intersection = set()
            is_first_link_in_transit = False
            
            for row in rows:
                rel_type = row['rel_type']
                duration_min = round(row['duration_sec'] / 60, 1)
                
                clean_from_name = row['from_name'].split(" (")[0]
                clean_to_name = row['to_name'].split(" (")[0]

                if rel_type == 'BOARD':
                    if current_seg:
                        if current_seg['type'] == 'TRANSIT':
                            current_seg['display_name'] = sorted(list(active_bus_intersection))
                        compressed_segments.append(current_seg)
                        
                    route_name = row['route_name'].replace(" 대기", "") if row['route_name'] else "정체불명 노선"
                    active_bus_intersection = {route_name}
                    is_first_link_in_transit = True
                    
                    current_seg = {
                        "type": "TRANSIT", "display_name": [], "segment_duration_min": duration_min, 
                        "total_distance_m": 0, "stop_count": 0, "stations": [clean_from_name]
                    }
                elif rel_type == 'NEXT_STOP':
                    if current_seg and current_seg['type'] == 'TRANSIT':
                        current_seg['segment_duration_min'] += duration_min
                        current_seg['total_distance_m'] += row['distance']
                        current_seg['stop_count'] += 1
                        if clean_to_name not in current_seg['stations']:
                            current_seg['stations'].append(clean_to_name)
                        
                        link_buses = set()
                        if row['route_name']:
                            link_buses = {b.strip() for b in row['route_name'].split(',') if b.strip()}
                        
                        if is_first_link_in_transit:
                            if link_buses: active_bus_intersection = link_buses.copy()
                            is_first_link_in_transit = False
                        else:
                            if link_buses: active_bus_intersection = active_bus_intersection.intersection(link_buses)
                elif rel_type == 'TRANSFER':
                    if current_seg:
                        if current_seg['type'] == 'TRANSIT':
                            current_seg['display_name'] = sorted(list(active_bus_intersection))
                        compressed_segments.append(current_seg)
                        
                    tf_seg = {
                        "type": "TRANSFER", "display_name": ["도보"], "segment_duration_min": duration_min,
                        "total_distance_m": row['distance'], "stop_count": 0, "stations": [clean_from_name, clean_to_name]
                    }
                    compressed_segments.append(tf_seg)
                    current_seg = None
                    active_bus_intersection = set()
                elif rel_type == 'ALIGHT':
                    if current_seg and current_seg['type'] == 'TRANSIT':
                        current_seg['segment_duration_min'] += duration_min
                        if clean_to_name not in current_seg['stations']:
                            current_seg['stations'].append(clean_to_name)
                        current_seg['display_name'] = sorted(list(active_bus_intersection))

            if current_seg:
                if current_seg['type'] == 'TRANSIT':
                    current_seg['display_name'] = sorted(list(active_bus_intersection))
                compressed_segments.append(current_seg)

            # [A] 연속된 도보 구간 및 단절된 역명 데이터 대폭 튜닝 가공부
            final_segments = []
            for seg in compressed_segments:
                if not seg['stations']: continue
                
                if seg['type'] == 'TRANSFER' and len(seg['stations']) >= 2:
                    if seg['stations'][0] == seg['stations'][-1] and seg['segment_duration_min'] == 0:
                        continue
                        
                if not final_segments:
                    final_segments.append(seg)
                else:
                    prev = final_segments[-1]
                    if prev['type'] == 'TRANSFER' and seg['type'] == 'TRANSFER':
                        prev['segment_duration_min'] += seg['segment_duration_min']
                        prev['total_distance_m'] += seg['total_distance_m']
                        prev['stations'] = [prev['stations'][0], seg['stations'][-1]]
                    else:
                        final_segments.append(seg)

            # [B] 도보 세그먼트의 역명 리스트를 [출발역, 도착역] 딱 2개로만 강제 고정
            for seg in final_segments:
                if seg['type'] == 'TRANSFER' and len(seg['stations']) > 2:
                    seg['stations'] = [seg['stations'][0], seg['stations'][-1]]
                
                clean_st = []
                for st in seg['stations']:
                    if not clean_st or clean_st[-1] != st:
                        clean_st.append(st)
                seg['stations'] = clean_st

            # 🎯 [슈퍼 패치 부품]: 정류장 컴포넌트 포함 관계 검증식 기동
            # 해당 경로 내부의 모든 정류소 코어 이름을 하나의 고유 집합으로 빌드합니다.
            current_path_stations = set()
            for s in final_segments:
                for st_name in s['stations']:
                    current_path_stations.add(clean_station_core_name(st_name))

            # 먼저 통과한 상위 효율 대안 경로(주로 버스 탑승형)의 정류소 집합들과 기하학적 비교를 수행합니다.
            is_substandard_duplicate = False
            for existing_set in existing_path_station_sets:
                # 💡 핵심 판정: 현재 경로의 핵심 거점 정류장들이 이미 등록된 더 빠른 경로의 거점들과
                #    85% 이상 일치하거나 상위 집합에 완전히 종속(Subset)된다면 '무의미한 걷기 뻥튀기 경로'로 간주하여 격리합니다.
                intersection_size = len(current_path_stations.intersection(existing_set))
                if len(current_path_stations) > 0:
                    match_ratio = intersection_size / float(len(current_path_stations))
                    if match_ratio >= 0.85 or current_path_stations.issubset(existing_set):
                        is_substandard_duplicate = True
                        break
            
            if is_substandard_duplicate:
                continue # 앞서 연산된 버스 탑승 대안에 밀려 장거리 도보 노선이 완벽하게 드랍됩니다.
                
            # 필터링을 무사히 통과한 유일무이한 거점 경로만 마스터 저장소에 기록
            existing_path_station_sets.append(current_path_stations)

            # 🛠️ [버그 수정 1]: 대중교통 레이어 기준의 정확한 환승 횟수 보정
            transit_seg_count = sum(1 for s in final_segments if s['type'] == 'TRANSIT')
            calculated_transfer = max(0, transit_seg_count - 1)

            # 🛠️ [버그 수정 2]: 정류장 간 비현실적인 '마라톤 도보 환승' 차단 필터
            has_marathon_walk = False
            for i, seg in enumerate(final_segments):
                if i == 0 or i == len(final_segments) - 1:
                    continue 
                if seg['type'] == 'TRANSFER' and seg['total_distance_m'] > 400:
                    has_marathon_walk = True
                    break
                    
            if has_marathon_walk:
                continue 

            results.append({
                "path_id": len(results),
                "total_duration_min": round(sum(s['segment_duration_min'] for s in final_segments), 1),
                "transfer_count": calculated_transfer, 
                "path_segments": final_segments
            })

        results.sort(key=lambda x: x['total_duration_min'])
        for i, res in enumerate(results): res['path_id'] = i
        return results
    
# ====== 🚀 실제 실행부 ======
if __name__ == "__main__":
    NEO4J_URI = os.getenv("NEO4J_URI")
    NEO4J_AUTH = (os.getenv("NEO4J_USERNAME"), os.getenv("NEO4J_PASSWORD")) 
    
    app = TransportApp(NEO4J_URI, auth=NEO4J_AUTH)
    
    # 그래프 삭제
    app.delete_gds_graph()
    # 그래프 빌드 실행
    app.build_gds_graph1()
    app.build_gds_graph2()
    app.build_gds_graph3()
    
    START_NODE_ID = "121000011"
    END_NODE_ID = "SUBWAY_2534"
    
    SEARCH_TIME = "14:30" 
    BLOCKED_STATIONS = [] # 우회 리스트
    
    print(f"\n🔍 [독립 3-Query 통합 라우터] {SEARCH_TIME} 연합 처리 가동...")
    
    combined_records = []
    path_counter = 0
    
    # --------------------------------------------------------------------------------
    # 1️⃣ Query 1: 시작/끝 대중교통 필수 탑승 및 하차 + 단거리 우회 버스보다 도보 환승 우대
    # --------------------------------------------------------------------------------
    query_1_result = app.get_optimal_path1(START_NODE_ID, END_NODE_ID, current_time=SEARCH_TIME, blocked_ids=BLOCKED_STATIONS)
    for r in query_1_result:
        r['path_idx'] = path_counter; combined_records.append(r); path_counter += 1
        
    # --------------------------------------------------------------------------------
    # 2️⃣ Query 2: 버스-지하철 / 지하철 크로스오버 복합망 + 긴 연속 도보 원천 봉쇄
    # --------------------------------------------------------------------------------
    query_2_result = app.get_optimal_path2(START_NODE_ID, END_NODE_ID, current_time=SEARCH_TIME, blocked_ids=BLOCKED_STATIONS)
    for r in query_2_result:
        r['path_idx'] = path_counter; combined_records.append(r); path_counter += 1
        
    # # --------------------------------------------------------------------------------
    # # 3️⃣ Query 3: 순수 버스 간 환승 전용망 + 긴 연속 도보 원천 봉쇄
    # # --------------------------------------------------------------------------------
    query_3_result = app.get_optimal_path3(START_NODE_ID, END_NODE_ID, current_time=SEARCH_TIME, blocked_ids=BLOCKED_STATIONS)
    for r in query_3_result:
        r['path_idx'] = path_counter; combined_records.append(r); path_counter += 1
        
    print(f"📦 독립 3-Query 최적 원본 레코드 취합 완료 (총 후보군: {len(combined_records)})") 
    
    # 최종 완벽 압축 포맷팅 수행 및 단일 리스트 정제 표출
    final_routes = app.format_perfect_routing_paths(combined_records)
    
    print("\n================= 🗺️ 최종 요구사항 만족 취합 대안 경로 출력 =================")
    print(json.dumps(final_routes, ensure_ascii=False, indent=2))
    
    app.close()